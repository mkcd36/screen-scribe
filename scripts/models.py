"""Shared data contract for WebinarScribe.

These types are the interface between the recorder, the session store
(`scripts/session.py`), the media tools (`scripts/media.py`) and the renderer
(`scripts/render.py`). Change them deliberately: the session folder on disk is
a contract (see CLAUDE.md, "The session folder is the contract").
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

SCHEMA_VERSION = 1

# Pipeline stages, in execution order. `notes` (optional LLM phase) is not here yet.
STAGES: tuple[str, ...] = ("audio", "transcribe", "render")

StageStatus = Literal["pending", "done", "failed"]


@dataclass(frozen=True)
class Bookmark:
    """One slide snapshot taken during recording (one line of bookmarks.jsonl)."""

    index: int  # 1-based, unique within a session, assigned by the recorder
    elapsed_s: float  # seconds on the recording timeline (pauses excluded)
    file: str  # path relative to the session root, e.g. "slides/slide_0007_00-14-32.png"
    wall_clock: str | None = None  # ISO-8601 local time the snap was taken, if known
    note: str = ""


@dataclass(frozen=True)
class Segment:
    """One transcript segment with timing, from whisper-cli JSON output."""

    start_s: float
    end_s: float
    text: str


@dataclass
class SessionState:
    """Contents of session.json."""

    title: str
    created_at: str  # ISO-8601
    schema_version: int = SCHEMA_VERSION
    # Recording file: relative to the session root, or absolute when re-processing
    # an existing .mp4 that lives elsewhere (never copy multi-GB recordings).
    recording: str = "recording.mp4"
    language: str = "en"
    prompt: str = ""  # jargon / keywords to guide whisper
    stages: dict[str, StageStatus] = field(default_factory=lambda: dict.fromkeys(STAGES, "pending"))
    # (start_s, end_s) wall-clock-relative pause intervals logged by the recorder.
    # Wall-clock seconds from Start, for reference only. OBS's clock already skips paused time
    # (spike 1, 2026-12-04), so slide elapsed_s values are video positions: never subtract these.
    pause_intervals: list[tuple[float, float]] = field(default_factory=list)
    finalized: bool = False  # recorder has stopped and closed the recording
