from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

from scripts.recorder import RecorderError, RecordStatus
from scripts.recorder.controller import (
    RecordingSession,
    finalize,
    find_unfinalized,
    recover,
    session_folder_name,
)
from scripts.session import load_session, read_bookmarks, save_session
from scripts.settings import Settings

NOW = datetime(2026, 12, 4, 18, 30, 0)


class FakeRecorder:
    def __init__(self, out_dir: Path, ext: str = ".mp4") -> None:
        self.out_dir = out_dir
        self.ext = ext
        self.duration = 0.0
        self.active = False
        self.paused = False
        self.directory: Path | None = None
        self.fail_start = False

    def start(self, directory: Path) -> None:
        if self.fail_start:
            raise RecorderError("OBS is not running")
        self.directory = directory
        self.active = True

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False

    def status(self) -> RecordStatus:
        return RecordStatus(self.active, self.paused, self.duration, 0)

    def screenshot(self, path: Path) -> None:
        path.write_bytes(b"\x89PNG fake")

    def stop(self) -> Path:
        self.active = False
        self.out_dir.mkdir(parents=True, exist_ok=True)
        out = self.out_dir / f"obs{self.ext}"
        out.write_bytes(b"video")
        return out

    def close(self) -> None:
        pass


class Clock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


def make(tmp_path: Path, ext: str = ".mp4", settings: Settings | None = None):
    rec = FakeRecorder(tmp_path / "obs_out", ext)
    clock = Clock()
    sess = RecordingSession(rec, settings or Settings(), clock=clock, wall=lambda: NOW)
    return rec, clock, sess


# --- folder name -------------------------------------------------------------------


def test_folder_name_basic() -> None:
    assert session_folder_name("Q4 Review: Plan", NOW) == "2026-12-04_1830_Q4_Review_Plan"


def test_folder_name_hostile_and_empty() -> None:
    name = session_folder_name('a<b>c:d"e/f\\g|h?i*j. ', NOW)
    slug = name.split("_", 2)[2]
    assert slug == "abcdefghij"
    assert not any(c in slug for c in '<>:"/\\|?*')
    assert session_folder_name("???", NOW).endswith("_webinar")
    assert session_folder_name("", NOW).endswith("_webinar")


def test_folder_name_cap_and_no_trailing_space() -> None:
    name = session_folder_name("x" * 100, NOW)
    assert len(name.split("_", 2)[2]) == 60
    assert not session_folder_name("a" * 59 + " b", NOW).endswith((" ", "."))


def test_start_collision_gets_suffix(tmp_path: Path) -> None:
    base = tmp_path / "base"
    _, _, s1 = make(tmp_path)
    _, _, s2 = make(tmp_path)
    r1 = s1.start("Demo", base_dir=base)
    r2 = s2.start("Demo", base_dir=base)
    assert r1.name == "2026-12-04_1830_Demo"
    assert r2.name == "2026-12-04_1830_Demo_2"


# --- full flow ---------------------------------------------------------------------


def test_full_flow(tmp_path: Path) -> None:
    rec, clock, sess = make(tmp_path)
    root = sess.start("Demo", prompt="kubernetes", language="de", base_dir=tmp_path / "base")
    assert rec.directory == root
    state = load_session(root)
    assert not state.finalized
    assert (state.language, state.prompt) == ("de", "kubernetes")

    rec.duration = 5.0
    sess.snap("intro")
    rec.duration = 65.0
    sess.snap()
    clock.t = 170.0
    sess.pause()
    assert load_session(root).pause_intervals == []  # stored on resume only
    clock.t = 190.0
    sess.resume()
    rec.duration = 120.0
    sess.snap()
    clock.t = 300.0
    assert sess.stop() == root

    bms = read_bookmarks(root)
    assert sorted(b.index for b in bms) == [1, 2, 3]
    by_index = {b.index: b for b in bms}
    assert [by_index[i].elapsed_s for i in (1, 2, 3)] == [5.0, 65.0, 120.0]
    assert by_index[1].note == "intro"
    assert all((root / b.file).is_file() for b in bms)
    state = load_session(root)
    assert state.pause_intervals == [(70.0, 90.0)]
    assert state.finalized
    assert state.recording == "recording.mp4"
    assert (root / "recording.mp4").is_file()


def test_snap_while_paused_raises(tmp_path: Path) -> None:
    _, _, sess = make(tmp_path)
    sess.start("Demo", base_dir=tmp_path / "base")
    sess.pause()
    with pytest.raises(RecorderError):
        sess.snap()


def test_pause_resume_misuse_raises(tmp_path: Path) -> None:
    _, _, sess = make(tmp_path)
    sess.start("Demo", base_dir=tmp_path / "base")
    with pytest.raises(RecorderError):
        sess.resume()
    sess.pause()
    with pytest.raises(RecorderError):
        sess.pause()


def test_toggle_pause(tmp_path: Path) -> None:
    _, _, sess = make(tmp_path)
    sess.start("Demo", base_dir=tmp_path / "base")
    assert sess.toggle_pause() is True
    assert sess.toggle_pause() is False


def test_stop_while_paused_closes_interval(tmp_path: Path) -> None:
    _, clock, sess = make(tmp_path)
    root = sess.start("Demo", base_dir=tmp_path / "base")
    clock.t = 110.0
    sess.pause()
    clock.t = 150.0
    sess.stop()
    assert load_session(root).pause_intervals == [(10.0, 50.0)]


def test_start_failure_leaves_unfinalized_folder(tmp_path: Path) -> None:
    rec, _, sess = make(tmp_path)
    rec.fail_start = True
    base = tmp_path / "base"
    with pytest.raises(RecorderError):
        sess.start("Demo", base_dir=base)
    assert [load_session(p).finalized for p in base.iterdir()] == [False]
    assert len(find_unfinalized(base)) == 1


# --- remux -------------------------------------------------------------------------


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_remux_mkv_to_mp4(tmp_path: Path) -> None:
    mkv = tmp_path / "obs_out" / "x.mkv"
    mkv.parent.mkdir()
    subprocess.run(  # noqa: S603
        [
            str(shutil.which("ffmpeg")),
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=1:size=64x64:rate=5",
            "-c:v",
            "libx264",
            str(mkv),
        ],
        check=True,
    )
    root = tmp_path / "s"
    root.mkdir()
    save_session(root, load_or_new(root))
    state = finalize(root, mkv, Settings())
    assert state.recording == "recording.mp4"
    assert state.finalized
    assert (root / "recording.mp4").stat().st_size > 0
    assert not (root / "recording.mkv").exists()
    assert not mkv.exists()
    assert not list(root.glob("*.partial.*"))


def test_remux_failure_keeps_mkv(tmp_path: Path) -> None:
    _, _, sess = make(tmp_path, ext=".mkv", settings=Settings(ffmpeg="/no/such/ffmpeg"))
    root = sess.start("Demo", base_dir=tmp_path / "base")
    sess.stop()
    state = load_session(root)
    assert state.finalized
    assert state.recording == "recording.mkv"
    assert (root / "recording.mkv").is_file()
    assert not (root / "recording.mp4").exists()


def test_no_remux_when_disabled(tmp_path: Path) -> None:
    settings = replace(Settings(), remux_to_mp4=False, ffmpeg="/no/such/ffmpeg")
    _, _, sess = make(tmp_path, ext=".mkv", settings=settings)
    root = sess.start("Demo", base_dir=tmp_path / "base")
    sess.stop()
    assert load_session(root).recording == "recording.mkv"


def load_or_new(root: Path):
    from scripts.session import new_session

    return new_session(root, "T")


# --- recovery ----------------------------------------------------------------------


def _crashed(base: Path, name: str, created: str) -> Path:
    from scripts.models import SessionState

    root = base / name
    root.mkdir(parents=True)
    save_session(root, SessionState(title=name, created_at=created))
    return root


def test_recover_crashed_session(tmp_path: Path) -> None:
    root = _crashed(tmp_path, "s1", "2026-12-04T18:30:00")
    leftover = root / "2026-12-04 18-30-00.mkv"
    leftover.write_bytes(b"video")
    settings = Settings(ffmpeg="/no/such/ffmpeg")  # remux fails; mkv kept
    state = recover(root, settings)
    assert state is not None
    assert state.finalized
    assert state.recording == "recording.mkv"
    assert (root / "recording.mkv").is_file()
    assert not leftover.exists()


def test_recover_ignores_partial_and_picks_newest(tmp_path: Path) -> None:
    root = _crashed(tmp_path, "s1", "2026-12-04T18:30:00")
    old = root / "old.mkv"
    new = root / "new.mkv"
    part = root / "recording.partial.mp4"
    for p in (old, new, part):
        p.write_bytes(p.name.encode())
    os.utime(old, (1000, 1000))
    os.utime(new, (2000, 2000))
    os.utime(part, (3000, 3000))
    state = recover(root, Settings(remux_to_mp4=False))
    assert state is not None
    assert (root / "recording.mkv").read_bytes() == b"new.mkv"


def test_recover_without_video_changes_nothing(tmp_path: Path) -> None:
    root = _crashed(tmp_path, "s1", "2026-12-04T18:30:00")
    assert recover(root, Settings()) is None
    assert not load_session(root).finalized


def test_recover_finalized_returns_state_untouched(tmp_path: Path) -> None:
    root = _crashed(tmp_path, "s1", "2026-12-04T18:30:00")
    state = load_session(root)
    state.finalized = True
    state.recording = "recording.mp4"
    save_session(root, state)
    (root / "stray.mkv").write_bytes(b"x")
    result = recover(root, Settings())
    assert result is not None
    assert result.recording == "recording.mp4"
    assert (root / "stray.mkv").is_file()


def test_find_unfinalized(tmp_path: Path) -> None:
    from scripts.models import SessionState

    b = _crashed(tmp_path, "b", "2026-12-05T10:00:00")
    a = _crashed(tmp_path, "a", "2026-12-04T10:00:00")
    done = _crashed(tmp_path, "done", "2026-12-03T10:00:00")
    save_session(done, SessionState(title="done", created_at="2026-12-03T10:00:00", finalized=True))
    (tmp_path / "not_a_session").mkdir()
    (tmp_path / "file.txt").write_text("x")
    assert find_unfinalized(tmp_path) == [a, b]
    assert find_unfinalized(tmp_path / "missing") == []


def test_failed_pause_write_does_not_leave_session_stuck_paused(tmp_path, monkeypatch):
    rec, _, sess = make(tmp_path)
    sess.start("t", base_dir=tmp_path / "out")
    sess.pause()

    def locked(*_a, **_k):
        raise PermissionError("session.json is locked")

    monkeypatch.setattr("scripts.recorder.controller.save_session", locked)
    sess.resume()  # OBS resumed; the failed write is logged, not raised
    assert not rec.paused
    assert sess.toggle_pause() is True  # can pause again


def test_stop_still_stops_obs_when_pause_write_fails(tmp_path, monkeypatch):
    rec, _, sess = make(tmp_path)
    sess.start("t", base_dir=tmp_path / "out")
    sess.pause()
    real_save = __import__("scripts.session", fromlist=["save_session"]).save_session
    calls = {"n": 0}

    def flaky(root, state):
        calls["n"] += 1
        if calls["n"] == 1:
            raise PermissionError("locked once")
        real_save(root, state)

    monkeypatch.setattr("scripts.recorder.controller.save_session", flaky)
    sess.stop()
    assert not rec.active
