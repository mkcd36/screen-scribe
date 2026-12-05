"""Recorder contract. The recorder writes the session folder; the pipeline reads it.

`Recorder` is the seam that keeps OBS swappable (CLAUDE.md: "The session folder is
the contract"). `scripts/recorder/obs.py` implements it over obs-websocket;
`scripts/recorder/controller.py` drives any implementation and owns the session
folder; tests use a fake.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class RecorderError(RuntimeError):
    """The recorder could not do what was asked. The message says how to fix it."""


@dataclass(frozen=True)
class RecordStatus:
    active: bool
    paused: bool
    duration_s: float  # recorder's own clock for the output (see DESIGN-REVIEW spike 1)
    bytes_written: int


class Recorder(Protocol):
    def start(self, directory: Path) -> None:
        """Point the recorder's output at `directory` and start recording."""
        ...

    def pause(self) -> None: ...

    def resume(self) -> None: ...

    def status(self) -> RecordStatus: ...

    def screenshot(self, path: Path) -> None:
        """Save a lossless PNG of the recorded source to `path` (absolute)."""
        ...

    def stop(self) -> Path:
        """Stop recording; return the absolute path of the finished output file."""
        ...

    def close(self) -> None: ...
