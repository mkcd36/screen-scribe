"""scribe: command-line entry point for the WebinarScribe processing pipeline."""

import shutil
from pathlib import Path
from typing import Annotated

import typer

from scripts import media, pipeline
from scripts.models import STAGES
from scripts.settings import default_settings_path, load_settings

app = typer.Typer(
    help="Turn a recorded webinar into a transcript and slide-annotated transcript.md, locally.",
    no_args_is_help=True,
)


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
    except (pipeline.PipelineError, media.ToolError, ValueError, FileNotFoundError) as exc:
        typer.secho(f"error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    typer.secho(f"done: {root / 'transcript.md'}", fg=typer.colors.GREEN)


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
