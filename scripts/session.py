"""On-disk session-folder store for WebinarScribe.

The session folder is the contract between the recorder and the processing
pipeline (see CLAUDE.md). Everything here is crash-safe: whole-file writes are
atomic, and the append-only bookmark log tolerates a torn last line.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import tempfile
import time
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from pathlib import Path
from typing import cast

from scripts.models import SCHEMA_VERSION, STAGES, Bookmark, SessionState, StageStatus

log = logging.getLogger(__name__)

VIDEO_SUFFIXES = (".mp4", ".mkv", ".mov")

# Windows: a target held open by an editor preview, indexer or antivirus raises
# PermissionError on replace. Retry briefly before giving up.
_RETRY_ATTEMPTS = 5
_RETRY_DELAY_S = 0.2


def replace_with_retry(src: Path, dst: Path) -> None:
    """`src.replace(dst)`, retrying PermissionError a few times (Windows file locks)."""
    for attempt in range(_RETRY_ATTEMPTS):
        try:
            src.replace(dst)
            return
        except PermissionError:
            if attempt == _RETRY_ATTEMPTS - 1:
                raise
            time.sleep(_RETRY_DELAY_S)


def format_hms(seconds: float) -> str:
    """Seconds -> "HH:MM:SS", floored. Hours are zero-padded to at least 2 digits."""
    total = int(seconds)
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def slide_filename(index: int, elapsed_s: float) -> str:
    """Session-relative slide path, e.g. "slides/slide_0007_00-14-32.png"."""
    return f"slides/slide_{index:04d}_{format_hms(elapsed_s).replace(':', '-')}.png"


@dataclass(frozen=True)
class SessionPaths:
    """Every file location inside a session folder, computed from the root."""

    root: Path
    recording: str = "recording.mp4"

    @classmethod
    def from_state(cls, root: Path, state: SessionState) -> SessionPaths:
        return cls(root, state.recording)

    @property
    def session_json(self) -> Path:
        return self.root / "session.json"

    @property
    def bookmarks(self) -> Path:
        return self.root / "bookmarks.jsonl"

    @property
    def slides_dir(self) -> Path:
        return self.root / "slides"

    @property
    def recording_path(self) -> Path:
        rec = Path(self.recording)
        return rec if rec.is_absolute() else self.root / rec

    @property
    def audio_wav(self) -> Path:
        return self.root / "audio.wav"

    @property
    def transcript_stem(self) -> Path:
        return self.root / "transcript"

    @property
    def transcript_json(self) -> Path:
        return self.root / "transcript.json"

    @property
    def transcript_srt(self) -> Path:
        return self.root / "transcript.srt"

    @property
    def transcript_txt(self) -> Path:
        return self.root / "transcript.txt"

    @property
    def transcript_md(self) -> Path:
        return self.root / "transcript.md"


def atomic_write_text(path: Path, text: str) -> None:
    """Write `text` to `path` atomically. On failure the old file stays and no temp file is left."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        replace_with_retry(Path(tmp_name), path)
    except BaseException:
        with contextlib.suppress(OSError):
            Path(tmp_name).unlink()
        raise


def save_session(root: Path, state: SessionState) -> None:
    # Serialize first: a bad value raises before anything touches the disk.
    text = json.dumps(asdict(state), indent=2) + "\n"
    atomic_write_text(SessionPaths(root).session_json, text)


def load_session(root: Path) -> SessionState:
    path = SessionPaths(root).session_json
    raw = json.loads(path.read_text(encoding="utf-8"))  # FileNotFoundError if missing
    version = raw.get("schema_version", SCHEMA_VERSION)
    if version > SCHEMA_VERSION:
        raise ValueError(
            f"{path}: schema_version {version} is newer than this tool supports "
            f"({SCHEMA_VERSION}); upgrade WebinarScribe"
        )
    known = {f.name for f in fields(SessionState)}
    kwargs = {k: v for k, v in raw.items() if k in known}
    stages = dict.fromkeys(STAGES, "pending")
    stages.update(kwargs.get("stages", {}))
    kwargs["stages"] = cast("dict[str, StageStatus]", stages)
    if "pause_intervals" in kwargs:
        kwargs["pause_intervals"] = [(float(a), float(b)) for a, b in kwargs["pause_intervals"]]
    return SessionState(**kwargs)


def new_session(
    root: Path,
    title: str,
    *,
    recording: str = "recording.mp4",
    language: str = "en",
    prompt: str = "",
    now: datetime | None = None,
) -> SessionState:
    """Create session.json under `root`; if one exists, return it unchanged."""
    try:
        return load_session(root)
    except FileNotFoundError:
        pass
    stamp = (now or datetime.now().astimezone()).isoformat(timespec="seconds")
    state = SessionState(
        title=title, created_at=stamp, recording=recording, language=language, prompt=prompt
    )
    save_session(root, state)
    return state


def session_for_target(target: Path) -> Path:
    """Map a CLI target (session folder or video file) to a session root."""
    if target.is_dir():
        paths = SessionPaths(target)
        if paths.session_json.exists():
            return target
        found = next(
            (n for n in ("recording.mp4", "recording.mkv") if (target / n).is_file()), None
        )
        if found is None:
            raise ValueError(f"{target} is not a session folder (no session.json or recording)")
        # A folder with a recording but no session.json was not made by the recorder
        # (which always writes session.json), so the recording is complete.
        state = new_session(target, target.name, recording=found)
        state.finalized = True
        save_session(target, state)
        return target
    if target.suffix.lower() in VIDEO_SUFFIXES:
        if not target.is_file():
            raise ValueError(f"video not found: {target}")
        root = target.parent / f"{target.stem}.scribe"
        resolved = str(target.resolve())
        state = new_session(root, target.stem, recording=resolved)
        if state.recording != resolved:
            raise ValueError(
                f"{root} already belongs to {state.recording}; "
                f"rename {target.name} so its session folder does not collide"
            )
        return root
    raise ValueError(
        f"{target}: expected a session folder or a video ({', '.join(VIDEO_SUFFIXES)})"
    )


def append_bookmark(root: Path, bm: Bookmark) -> None:
    path = SessionPaths(root).bookmarks
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(asdict(bm), separators=(",", ":")) + "\n"
    # After a crash mid-write the file may end in a torn fragment with no newline;
    # start on a fresh line so the new bookmark is not glued onto it.
    if path.is_file() and path.stat().st_size > 0:
        with path.open("rb") as f:
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                line = "\n" + line
    with path.open("a", encoding="utf-8", newline="") as f:
        f.write(line)
        f.flush()
        os.fsync(f.fileno())


def read_bookmarks(root: Path) -> list[Bookmark]:
    path = SessionPaths(root).bookmarks
    if not path.exists():
        return []
    numbered = [
        (n, line)
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if line.strip()
    ]
    known = {f.name for f in fields(Bookmark)}
    result: list[Bookmark] = []
    for pos, (n, line) in enumerate(numbered):
        try:
            data = json.loads(line)
            bm = Bookmark(**{k: v for k, v in data.items() if k in known})
            if (
                not isinstance(bm.index, int)
                or isinstance(bm.index, bool)
                or not isinstance(bm.elapsed_s, int | float)
                or isinstance(bm.elapsed_s, bool)
                or not isinstance(bm.file, str)
            ):
                raise TypeError("index must be int, elapsed_s a number, file a string")
            result.append(bm)
        except (ValueError, TypeError, AttributeError) as exc:
            if pos == len(numbered) - 1:
                log.warning("%s: skipping unreadable last line %d (crash mid-write?)", path, n)
                continue
            raise ValueError(f"{path}: bad bookmark on line {n}: {exc}") from exc
    return sorted(result, key=lambda b: (b.elapsed_s, b.index))


def is_stale(output: Path, inputs: list[Path]) -> bool:
    """True if `output` is missing or any existing input is newer than it."""
    if not output.exists():
        return True
    out_mtime = output.stat().st_mtime
    return any(i.exists() and i.stat().st_mtime > out_mtime for i in inputs)


def mark_stage(root: Path, stage: str, status: StageStatus) -> SessionState:
    if stage not in STAGES:
        raise ValueError(f"unknown stage {stage!r}; expected one of {STAGES}")
    state = load_session(root)
    state.stages[stage] = status
    save_session(root, state)
    return state
