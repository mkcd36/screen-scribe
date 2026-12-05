"""`scribe record` and `scribe recover`, driven through the CLI with a fake OBS."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from scripts import cli
from scripts.recorder import RecorderError, RecordStatus
from scripts.session import load_session, new_session, read_bookmarks


class FakeOBS:
    def __init__(self) -> None:
        self.directory: Path | None = None
        self.active = False
        self.paused = False
        self.duration = 0.0
        self.closed = False

    def start(self, directory: Path) -> None:
        self.directory = directory
        self.active = True

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False

    def status(self) -> RecordStatus:
        self.duration += 5.0
        return RecordStatus(self.active, self.paused, self.duration, 0)

    def screenshot(self, path: Path) -> None:
        path.write_bytes(b"png")

    def stop(self) -> Path:
        assert self.directory is not None
        self.active = False
        out = self.directory / "2026-12-04 18-30-00.mp4"
        out.write_bytes(b"video")
        return out

    def close(self) -> None:
        self.closed = True

    def reset_record_directory(self, base: Path) -> None:
        self.reset_base = base


@pytest.fixture
def env(tmp_path, monkeypatch):
    base = tmp_path / "out"
    monkeypatch.setenv("SCRIBE_SETTINGS", str(tmp_path / "none.json"))
    monkeypatch.setenv("SCRIBE_OUTPUT_BASE", str(base))
    monkeypatch.setattr(cli.hotkey, "available", lambda: False)
    fake = FakeOBS()
    monkeypatch.setattr(cli, "connect_obs", lambda settings, password: fake)
    return base, fake


def only_session(base: Path) -> Path:
    (root,) = list(base.iterdir())
    return root


def test_record_snaps_pauses_and_finalizes(env):
    base, fake = env
    result = CliRunner().invoke(
        cli.app, ["record", "-t", "Deep Dive", "--no-process"], input="\ns\np\np\nq\n"
    )
    assert result.exit_code == 0, result.output
    root = only_session(base)
    state = load_session(root)
    assert state.finalized
    assert state.recording == "recording.mp4"
    assert len(state.pause_intervals) == 1
    assert [b.index for b in read_bookmarks(root)] == [1, 2]
    assert fake.closed


def test_record_eof_stops_gracefully(env):
    base, _ = env
    result = CliRunner().invoke(cli.app, ["record", "-t", "x", "--no-process"], input="\n")
    assert result.exit_code == 0, result.output
    assert load_session(only_session(base)).finalized


def test_record_connect_failure_is_one_line(env, monkeypatch):
    def boom(settings, password):
        raise RecorderError("could not reach OBS at localhost:4455")

    monkeypatch.setattr(cli, "connect_obs", boom)
    result = CliRunner().invoke(cli.app, ["record", "-t", "x"])
    assert result.exit_code == 1
    assert "could not reach OBS" in result.output
    assert "Traceback" not in result.output


def test_record_stop_failure_points_to_recover(env, monkeypatch):
    base, fake = env

    def bad_stop() -> Path:
        raise RecorderError("Lost contact with OBS")

    monkeypatch.setattr(fake, "stop", bad_stop)
    result = CliRunner().invoke(cli.app, ["record", "-t", "x", "--no-process"], input="q\n")
    assert result.exit_code == 1
    assert "scribe recover" in result.output
    assert fake.closed
    assert not load_session(only_session(base)).finalized


def _crashed(base: Path, name: str, age_s: float) -> Path:
    root = base / name
    new_session(root, name)
    video = root / "2026-12-04 18-30-00.mkv"
    video.write_bytes(b"video")
    old = time.time() - age_s
    os.utime(video, (old, old))
    return root


def test_recover_finalizes_old_and_skips_fresh(env, monkeypatch):
    base, _ = env
    monkeypatch.setenv("SCRIBE_REMUX_TO_MP4", "false")
    old = _crashed(base, "old", 3600)
    fresh = _crashed(base, "fresh", 1)
    result = CliRunner().invoke(cli.app, ["recover"])
    assert result.exit_code == 0, result.output
    assert load_session(old).finalized
    assert load_session(old).recording == "recording.mkv"
    assert not load_session(fresh).finalized
    assert "still being written" in result.output


def test_recover_nothing(env):
    result = CliRunner().invoke(cli.app, ["recover"])
    assert result.exit_code == 0
    assert "nothing to recover" in result.output


def test_tracebacks_never_show_locals():
    # The OBS client's repr contains the password; typer's default would print it.
    assert cli.app.pretty_exceptions_show_locals is False


def test_snap_disk_error_keeps_recording(env, monkeypatch):
    base, _ = env

    def full_disk(*_a, **_k):
        raise OSError("No space left on device")

    monkeypatch.setattr("scripts.recorder.controller.append_bookmark", full_disk)
    result = CliRunner().invoke(cli.app, ["record", "-t", "x", "--no-process"], input="s\nq\n")
    assert result.exit_code == 0, result.output
    assert "snap failed" in result.output
    assert load_session(only_session(base)).finalized


def test_unexpected_error_still_stops_obs(env, monkeypatch):
    _, fake = env

    def explode(*_a, **_k):
        raise RuntimeError("bug")

    monkeypatch.setattr(cli, "_record_loop", explode)
    result = CliRunner().invoke(cli.app, ["record", "-t", "x", "--no-process"])
    assert result.exit_code != 0
    assert not fake.active  # OBS was told to stop
    assert fake.closed


def test_recover_refuses_while_obs_is_recording(env, monkeypatch):
    base, fake = env
    monkeypatch.setenv("SCRIBE_REMUX_TO_MP4", "false")
    paused = _crashed(base, "paused", 3600)  # old file: a long pause looks like a crash
    fake.active = True
    result = CliRunner().invoke(cli.app, ["recover"])
    assert result.exit_code == 1
    assert "OBS is recording right now" in result.output
    assert not load_session(paused).finalized


def test_recover_proceeds_when_obs_is_not_running(env, monkeypatch):
    base, _ = env
    monkeypatch.setenv("SCRIBE_REMUX_TO_MP4", "false")

    def unreachable(settings, password):
        raise RecorderError("Could not reach OBS")

    monkeypatch.setattr(cli, "connect_obs", unreachable)
    old = _crashed(base, "old", 3600)
    result = CliRunner().invoke(cli.app, ["recover"])
    assert result.exit_code == 0, result.output
    assert load_session(old).finalized
