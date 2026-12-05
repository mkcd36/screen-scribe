"""scribe: command-line entry point for the WebinarScribe processing pipeline."""

import contextlib
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer

from scripts import media, pipeline
from scripts.credentials import obs_password
from scripts.models import STAGES
from scripts.recorder import RecorderError, hotkey
from scripts.recorder.controller import RecordingSession, find_unfinalized
from scripts.recorder.controller import recover as recover_session
from scripts.recorder.obs import connect_obs
from scripts.session import VIDEO_SUFFIXES
from scripts.settings import Settings, default_settings_path, load_settings, output_base

app = typer.Typer(
    help="Turn a recorded webinar into a transcript and slide-annotated transcript.md, locally.",
    no_args_is_help=True,
    # Tracebacks must never render local variables: the OBS client's repr holds the password.
    pretty_exceptions_show_locals=False,
)

# Errors that a snap or pause can hit without the recording itself being lost.
_RECOVERABLE = (RecorderError, OSError, ValueError)


@app.command()
def process(
    target: Annotated[Path, typer.Argument(help="Session folder or an existing .mp4/.mkv/.mov")],
    from_stage: Annotated[
        str | None,
        typer.Option("--from", help=f"Re-run from this stage: {', '.join(STAGES)}"),
    ] = None,
    force: Annotated[bool, typer.Option("--force", help="Re-run every stage")] = False,
) -> None:
    """Run audio -> transcribe -> render on a session, skipping stages that are up to date."""
    settings = load_settings()
    try:
        root = pipeline.resolve_target(target)
        pipeline.run(root, settings, from_stage=from_stage, force=force, log=typer.echo)
    except (pipeline.PipelineError, media.ToolError, ValueError, OSError) as exc:
        typer.secho(f"error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    typer.secho(f"done: {root / 'transcript.md'}", fg=typer.colors.GREEN)


RECOVER_QUIET_S = 60  # a video modified this recently may still be recording


def _locked[T](lock: threading.Lock, fn: Callable[[], T]) -> T:
    with lock:
        return fn()


def _record_loop(rec: RecordingSession, settings: Settings, lock: threading.Lock) -> None:
    """Terminal controls: Enter/s snaps, p pauses or resumes, q stops. EOF stops too."""

    def snap() -> None:
        try:
            bm = _locked(lock, rec.snap)
            typer.echo(f"  snap {bm.index}: {bm.file}")
        except _RECOVERABLE as exc:
            typer.secho(f"  snap failed: {exc}", fg=typer.colors.YELLOW, err=True)

    listener: hotkey.HotkeyListener | None = None
    if hotkey.available():
        try:
            listener = hotkey.HotkeyListener(settings.snap_hotkey, snap)
            listener.start()
            typer.echo(f"Global hotkey {hotkey.format_hotkey(settings.snap_hotkey)} snaps a slide.")
        except (hotkey.HotkeyError, ValueError) as exc:
            typer.secho(f"hotkey unavailable ({exc}); use Enter here", fg=typer.colors.YELLOW)
            listener = None
    typer.echo("Controls: Enter or s = snap, p = pause/resume, q = stop.")
    try:
        while True:
            try:
                line = input().strip().lower()
            except EOFError:
                break
            if line in ("", "s"):
                snap()
            elif line == "p":
                try:
                    paused = _locked(lock, rec.toggle_pause)
                    typer.echo("  paused" if paused else "  resumed")
                except _RECOVERABLE as exc:
                    typer.secho(f"  {exc}", fg=typer.colors.YELLOW, err=True)
            elif line == "q":
                break
            else:
                typer.echo("  ? Enter/s snap, p pause/resume, q stop")
    finally:
        if listener is not None:
            listener.stop()


@app.command()
def record(
    title: Annotated[str, typer.Option("--title", "-t", help="Webinar title")],
    prompt: Annotated[str, typer.Option(help="Jargon/names to bias transcription")] = "",
    language: Annotated[str | None, typer.Option(help="Spoken language code")] = None,
    process_after: Annotated[
        bool, typer.Option("--process/--no-process", help="Transcribe after stopping")
    ] = True,
) -> None:
    """Record through OBS, snapping slides on demand, then process the session."""
    settings = load_settings()
    try:
        recorder = connect_obs(settings, obs_password())
    except RecorderError as exc:
        typer.secho(f"error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    rec = RecordingSession(recorder, settings)
    lock = threading.Lock()
    root: Path | None = None
    stop_attempted = False

    def stop() -> None:
        nonlocal stop_attempted
        stop_attempted = True
        _locked(lock, rec.stop)

    try:
        root = rec.start(title, prompt=prompt, language=language or settings.language)
        typer.secho(f"Recording to {root}", fg=typer.colors.GREEN)
        try:
            _record_loop(rec, settings, lock)
        except KeyboardInterrupt:
            typer.echo("\nstopping...")
        stop()
        typer.secho(f"saved: {root}", fg=typer.colors.GREEN)
    except (RecorderError, OSError, ValueError, media.ToolError) as exc:
        typer.secho(f"error: {exc}", fg=typer.colors.RED, err=True)
        if root is not None:
            typer.echo("Stop the recording in OBS if it is still running, then run: scribe recover")
        raise typer.Exit(code=1) from exc
    finally:
        # Any path out that never asked OBS to stop (an unexpected error, Ctrl+C before the
        # loop) still tries once, so OBS is not left recording with nobody watching it.
        if root is not None and not stop_attempted:
            with contextlib.suppress(Exception):
                stop()
        recorder.close()
    if process_after and root is not None:
        process(root)


@app.command()
def recover() -> None:
    """Finalize sessions left behind by a crash or a lost OBS connection."""
    settings = load_settings()
    roots = find_unfinalized(output_base(settings))
    if not roots:
        typer.echo("nothing to recover")
        return
    # A paused recording leaves its file untouched for minutes, so file age alone cannot tell
    # a crash from a live session. If OBS answers and is recording, leave everything alone.
    try:
        obs = connect_obs(settings, obs_password())
    except RecorderError:
        obs = None  # OBS is not running: nothing can still be recording
    if obs is not None:
        try:
            live = obs.status().active
            if not live:  # a crash left OBS saving into a session folder: point it back
                obs.reset_record_directory(output_base(settings))
        except RecorderError:
            live = False
        finally:
            obs.close()
        if live:
            typer.secho(
                "OBS is recording right now. Stop it in OBS first, then run scribe recover.",
                fg=typer.colors.RED,
                err=True,
            )
            raise typer.Exit(code=1)
    failed = False
    for root in roots:
        newest = max(
            (p.stat().st_mtime for p in root.iterdir() if p.suffix.lower() in VIDEO_SUFFIXES),
            default=None,
        )
        if newest is not None and time.time() - newest < RECOVER_QUIET_S:
            typer.secho(f"skip (still being written?): {root}", fg=typer.colors.YELLOW)
            continue
        try:
            state = recover_session(root, settings)
        except (OSError, ValueError, media.ToolError) as exc:
            typer.secho(f"error: {root}: {exc}", fg=typer.colors.RED, err=True)
            failed = True
            continue
        if state is None:
            typer.secho(f"no video found, left as is: {root}", fg=typer.colors.YELLOW)
        else:
            typer.secho(f"recovered: {root} ({state.recording})", fg=typer.colors.GREEN)
    if failed:
        raise typer.Exit(code=1)


@app.command()
def doctor() -> None:
    """Check that ffmpeg, ffprobe, whisper-cli and the model files are configured."""
    settings = load_settings()
    typer.echo(f"settings file: {default_settings_path()}")
    ok = True
    for label, binary in (
        ("ffmpeg", settings.ffmpeg),
        ("ffprobe", settings.ffprobe),
        ("whisper-cli", settings.whisper_cli),
    ):
        found = shutil.which(binary)
        ok &= found is not None
        typer.echo(f"  {'ok ' if found else 'MISSING'} {label}: {found or binary}")
    for label, value, required in (
        ("whisper model", settings.whisper_model, True),
        ("VAD model", settings.vad_model, False),
    ):
        exists = bool(value) and Path(value).is_file()
        if required:
            ok &= exists
        status = "ok " if exists else ("MISSING" if required else "warn")
        typer.echo(f"  {status} {label}: {value or '(not set)'}")
    if not ok:
        raise typer.Exit(code=1)


@app.command()
def version() -> None:
    """Print the version."""
    typer.echo("webinar-scribe 0.1.0")


if __name__ == "__main__":
    app()
