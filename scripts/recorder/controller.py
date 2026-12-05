"""Drive a `Recorder` and own the session folder during a live recording.

The folder this writes is the contract `scribe process` reads (CLAUDE.md): session.json,
bookmarks.jsonl, slides/, and recording.mp4 (or recording.mkv if remux fails).
"""

from __future__ import annotations

import contextlib
import logging
import shutil
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from scripts.media import ToolError, run_tool
from scripts.models import Bookmark, SessionState
from scripts.recorder import Recorder, RecorderError
from scripts.session import (
    VIDEO_SUFFIXES,
    append_bookmark,
    load_session,
    new_session,
    read_bookmarks,
    replace_with_retry,
    save_session,
    slide_filename,
)
from scripts.settings import Settings, output_base

log = logging.getLogger(__name__)

_SLUG_MAX = 60
_PARTIAL_MARK = ".partial."


def session_folder_name(title: str, now: datetime) -> str:
    """ "YYYY-MM-DD_HHMM_<slug>"; the slug is safe as a Windows folder name."""
    kept = "".join(
        "_" if ch == " " else ch for ch in title.strip() if ch == " " or ch.isalnum() or ch in "-_"
    )
    slug = kept[:_SLUG_MAX].rstrip(" .") or "webinar"
    return f"{now:%Y-%m-%d_%H%M}_{slug}"


class RecordingSession:
    def __init__(
        self,
        recorder: Recorder,
        settings: Settings,
        *,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], datetime] = datetime.now,
    ) -> None:
        self._recorder = recorder
        self._settings = settings
        self._clock = clock
        self._wall = wall
        self._root: Path | None = None
        self._t0 = 0.0
        self._pause_start: float | None = None

    @property
    def root(self) -> Path:
        if self._root is None:
            raise RecorderError("No recording has been started.")
        return self._root

    def start(
        self,
        title: str,
        *,
        prompt: str = "",
        language: str = "en",
        base_dir: Path | None = None,
    ) -> Path:
        base = base_dir or output_base(self._settings)
        base.mkdir(parents=True, exist_ok=True)
        name = session_folder_name(title, self._wall())
        root = base / name
        n = 1
        while True:
            try:
                root.mkdir()
                break
            except FileExistsError:
                n += 1
                root = base / f"{name}_{n}"
        new_session(root, title, language=language, prompt=prompt, now=self._wall())
        self._root = root
        self._pause_start = None
        # On failure the folder stays unfinalized so `recover` can see it.
        self._recorder.start(root)
        # pause_intervals are wall-clock seconds from the moment OBS confirmed Start. Slide times
        # use OBS's own outputDuration; spike 1 settles whether that already excludes pauses.
        self._t0 = self._clock()
        return root

    def snap(self, note: str = "") -> Bookmark:
        root = self.root
        status = self._recorder.status()
        if not status.active:
            raise RecorderError("Not recording; start a recording before snapping a slide.")
        if status.paused:
            raise RecorderError("Recording is paused; resume before snapping a slide.")
        elapsed = status.duration_s
        index = max((b.index for b in read_bookmarks(root)), default=0) + 1
        file = slide_filename(index, elapsed)
        (root / file).parent.mkdir(parents=True, exist_ok=True)
        self._recorder.screenshot(root / file)
        bm = Bookmark(
            index=index,
            elapsed_s=elapsed,
            file=file,
            wall_clock=self._wall().astimezone().isoformat(timespec="seconds"),
            note=note,
        )
        append_bookmark(root, bm)
        return bm

    def _now_s(self) -> float:
        return self._clock() - self._t0

    def pause(self) -> None:
        _ = self.root  # raises if nothing was started
        if self._pause_start is not None:
            raise RecorderError("Recording is already paused.")
        self._recorder.pause()
        self._pause_start = self._now_s()

    def resume(self) -> None:
        if self._pause_start is None:
            raise RecorderError("Recording is not paused.")
        self._recorder.resume()
        self._close_pause()

    def _close_pause(self) -> None:
        """Record the open pause interval. Never raises: OBS has already resumed or stopped by
        now, so a failed write must not leave this object believing it is still paused."""
        root = self.root
        start, self._pause_start = self._pause_start, None
        if start is None:
            return
        try:
            state = load_session(root)
            state.pause_intervals.append((start, self._now_s()))
            save_session(root, state)
        except (OSError, ValueError) as exc:
            log.warning("could not record the pause interval in session.json: %s", exc)

    def toggle_pause(self) -> bool:
        """Pause or resume. Returns True if now paused."""
        if self._pause_start is None:
            self.pause()
            return True
        self.resume()
        return False

    def stop(self) -> Path:
        root = self.root
        out = self._recorder.stop()
        self._close_pause()  # stopped while paused: close the open interval
        finalize(root, out, self._settings)
        return root


def _move_into(src: Path, dst: Path) -> None:
    if src.resolve() == dst.resolve():
        return
    if src.parent.stat().st_dev == dst.parent.stat().st_dev:
        replace_with_retry(src, dst)
    else:
        shutil.move(src, dst)


def finalize(root: Path, output: Path, settings: Settings) -> SessionState:
    """Move the recorder's output into the session, remux to mp4 if wanted, mark finalized."""
    ext = output.suffix.lower()
    target = root / f"recording{ext}"
    _move_into(output, target)
    final = target
    if settings.remux_to_mp4 and ext != ".mp4":
        mp4 = root / "recording.mp4"
        partial = root / f"recording{_PARTIAL_MARK}mp4"
        cmd = [
            settings.ffmpeg,
            "-hide_banner",
            "-nostdin",
            "-y",
            "-i",
            str(target),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(partial),
        ]
        try:
            run_tool(cmd)
            replace_with_retry(partial, mp4)
            target.unlink()
            final = mp4
        except (ToolError, OSError) as exc:
            log.warning("remux to mp4 failed; keeping %s: %s", target.name, exc)
            with contextlib.suppress(OSError):
                partial.unlink()
    state = load_session(root)
    state.recording = final.name
    state.finalized = True
    save_session(root, state)
    return state


def find_unfinalized(base: Path) -> list[Path]:
    """Session folders directly under `base` whose recording was never finalized, oldest first."""
    try:
        entries = sorted(base.iterdir())
    except FileNotFoundError:
        return []
    found: list[tuple[str, str, Path]] = []
    for entry in entries:
        if not entry.is_dir():
            continue
        try:
            state = load_session(entry)
        except (OSError, ValueError):
            continue
        if not state.finalized:
            found.append((state.created_at, entry.name, entry))
    return [p for _, _, p in sorted(found)]


def recover(root: Path, settings: Settings) -> SessionState | None:
    """Finalize a crashed session from the newest video in it; None if there is no video."""
    state = load_session(root)
    if state.finalized:
        return state
    videos = [
        p
        for p in root.iterdir()
        if p.suffix.lower() in VIDEO_SUFFIXES and _PARTIAL_MARK not in p.name and p.is_file()
    ]
    if not videos:
        return None
    newest = max(videos, key=lambda p: p.stat().st_mtime)
    return finalize(root, newest, settings)
