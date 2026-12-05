from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from pathlib import Path

import pytest

from scripts.models import SCHEMA_VERSION, STAGES, Bookmark, SessionState
from scripts.session import (
    SessionPaths,
    append_bookmark,
    atomic_write_text,
    format_hms,
    is_stale,
    load_session,
    mark_stage,
    new_session,
    read_bookmarks,
    save_session,
    session_for_target,
    slide_filename,
)


def test_format_hms() -> None:
    assert format_hms(3725.9) == "01:02:05"
    assert format_hms(0) == "00:00:00"
    assert format_hms(360000) == "100:00:00"


def test_slide_filename() -> None:
    assert slide_filename(7, 872) == "slides/slide_0007_00-14-32.png"


def test_paths_relative_and_absolute(tmp_path: Path) -> None:
    p = SessionPaths(tmp_path)
    assert p.session_json == tmp_path / "session.json"
    assert p.bookmarks == tmp_path / "bookmarks.jsonl"
    assert p.slides_dir == tmp_path / "slides"
    assert p.recording_path == tmp_path / "recording.mp4"
    assert p.audio_wav == tmp_path / "audio.wav"
    assert p.transcript_stem == tmp_path / "transcript"
    assert p.transcript_json == tmp_path / "transcript.json"
    assert p.transcript_srt == tmp_path / "transcript.srt"
    assert p.transcript_txt == tmp_path / "transcript.txt"
    assert p.transcript_md == tmp_path / "transcript.md"
    abs_rec = str(tmp_path / "elsewhere" / "talk.mp4")
    assert SessionPaths(tmp_path, abs_rec).recording_path == Path(abs_rec)


def test_from_state(tmp_path: Path) -> None:
    state = SessionState(title="t", created_at="x", recording="a.mkv")
    assert SessionPaths.from_state(tmp_path, state).recording_path == tmp_path / "a.mkv"


def test_atomic_write_creates_parents(tmp_path: Path) -> None:
    target = tmp_path / "a" / "b" / "f.txt"
    atomic_write_text(target, "hi")
    assert target.read_text() == "hi"
    assert [p.name for p in target.parent.iterdir()] == ["f.txt"]


def test_atomic_write_failure_keeps_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "f.txt"
    target.write_text("old")

    def boom(*_a: object, **_k: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(Path, "replace", boom)
    with pytest.raises(OSError, match="disk full"):
        atomic_write_text(target, "new")
    assert target.read_text() == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["f.txt"]


def test_save_session_serialization_failure_keeps_old(tmp_path: Path) -> None:
    state = new_session(tmp_path, "T")
    before = (tmp_path / "session.json").read_text()
    state.prompt = object()  # type: ignore[assignment]  # not JSON serializable
    with pytest.raises(TypeError):
        save_session(tmp_path, state)
    assert (tmp_path / "session.json").read_text() == before
    assert [p.name for p in tmp_path.iterdir()] == ["session.json"]


def test_save_load_roundtrip(tmp_path: Path) -> None:
    state = SessionState(title="T", created_at="2026-01-01T00:00:00", pause_intervals=[(1.0, 2.5)])
    save_session(tmp_path, state)
    raw = json.loads((tmp_path / "session.json").read_text())
    assert raw["pause_intervals"] == [[1.0, 2.5]]
    assert (tmp_path / "session.json").read_text().startswith("{\n  ")
    loaded = load_session(tmp_path)
    assert loaded == state
    assert loaded.pause_intervals == [(1.0, 2.5)]


def test_load_missing(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_session(tmp_path)


def test_load_partial_and_unknown_keys(tmp_path: Path) -> None:
    (tmp_path / "session.json").write_text(
        json.dumps(
            {
                "title": "Old",
                "created_at": "2026-01-01",
                "stages": {"audio": "done"},
                "future_field": 1,
            }
        )
    )
    s = load_session(tmp_path)
    assert s.title == "Old"
    assert s.language == "en"
    assert s.recording == "recording.mp4"
    assert s.pause_intervals == []
    assert s.stages["audio"] == "done"
    for stage in STAGES:
        assert stage in s.stages
    assert s.stages["render"] == "pending"


def test_load_future_schema(tmp_path: Path) -> None:
    (tmp_path / "session.json").write_text(
        json.dumps({"title": "x", "created_at": "y", "schema_version": SCHEMA_VERSION + 1})
    )
    with pytest.raises(ValueError, match="schema_version"):
        load_session(tmp_path)


def test_new_session_creates_and_is_idempotent(tmp_path: Path) -> None:
    root = tmp_path / "s"
    now = datetime(2026, 12, 4, 10, 30, 0)
    s = new_session(root, "Talk", language="de", prompt="kubernetes", now=now)
    assert s.created_at == "2026-12-04T10:30:00"
    assert s.language == "de"
    assert s.prompt == "kubernetes"
    again = new_session(root, "Other title", now=datetime(2030, 1, 1))
    assert again == s
    assert load_session(root) == s


def test_new_session_default_now(tmp_path: Path) -> None:
    s = new_session(tmp_path / "s", "T")
    datetime.fromisoformat(s.created_at)


def test_session_for_target_directory(tmp_path: Path) -> None:
    (tmp_path / "recording.mkv").write_bytes(b"")
    assert session_for_target(tmp_path) == tmp_path


def test_session_for_target_directory_with_session_json(tmp_path: Path) -> None:
    new_session(tmp_path, "T")
    assert session_for_target(tmp_path) == tmp_path


def test_session_for_target_empty_directory(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="not a session folder"):
        session_for_target(tmp_path)


@pytest.mark.parametrize("name", ["talk.mp4", "talk.MKV", "talk.Mov"])
def test_session_for_target_video(tmp_path: Path, name: str) -> None:
    video = tmp_path / name
    video.write_bytes(b"data")
    root = session_for_target(video)
    assert root == tmp_path / "talk.scribe"
    state = load_session(root)
    assert state.title == "talk"
    assert state.recording == str(video.resolve())
    assert SessionPaths.from_state(root, state).recording_path == video.resolve()
    assert video.read_bytes() == b"data"
    assert [p.name for p in tmp_path.iterdir() if p.is_file()] == [name]


def test_session_for_target_other(tmp_path: Path) -> None:
    f = tmp_path / "notes.txt"
    f.write_text("x")
    with pytest.raises(ValueError, match="expected a session folder"):
        session_for_target(f)


def test_bookmarks_roundtrip_sorted(tmp_path: Path) -> None:
    assert read_bookmarks(tmp_path) == []
    b2 = Bookmark(2, 20.0, slide_filename(2, 20), note="b")
    b1 = Bookmark(1, 10.0, slide_filename(1, 10), wall_clock="2026-12-04T10:00:00")
    append_bookmark(tmp_path, b2)
    append_bookmark(tmp_path, b1)
    assert read_bookmarks(tmp_path) == [b1, b2]
    lines = (tmp_path / "bookmarks.jsonl").read_text().splitlines()
    assert len(lines) == 2
    assert ", " not in lines[0]
    assert ": " not in lines[0]


def test_bookmarks_blank_lines_and_unknown_keys(tmp_path: Path) -> None:
    (tmp_path / "bookmarks.jsonl").write_text(
        '\n{"index": 1, "elapsed_s": 1.0, "file": "f.png", "extra": 9}\n\n   \n'
    )
    assert read_bookmarks(tmp_path) == [Bookmark(1, 1.0, "f.png")]


def test_bookmarks_truncated_last_line(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    good = json.dumps({"index": 1, "elapsed_s": 1.0, "file": "f.png"})
    (tmp_path / "bookmarks.jsonl").write_text(good + '\n{"index": 2, "elap')
    with caplog.at_level(logging.WARNING):
        assert read_bookmarks(tmp_path) == [Bookmark(1, 1.0, "f.png")]
    assert any(r.levelno == logging.WARNING for r in caplog.records)


def test_bookmarks_truncated_last_line_before_trailing_blank(tmp_path: Path) -> None:
    good = json.dumps({"index": 1, "elapsed_s": 1.0, "file": "f.png"})
    (tmp_path / "bookmarks.jsonl").write_text(good + '\n{"index": 2\n\n')
    assert len(read_bookmarks(tmp_path)) == 1


def test_bookmarks_bad_middle_line(tmp_path: Path) -> None:
    good = json.dumps({"index": 1, "elapsed_s": 1.0, "file": "f.png"})
    (tmp_path / "bookmarks.jsonl").write_text(good + "\nnot json\n" + good + "\n")
    with pytest.raises(ValueError, match="line 2"):
        read_bookmarks(tmp_path)


def test_is_stale(tmp_path: Path) -> None:
    out = tmp_path / "out"
    inp = tmp_path / "in"
    assert is_stale(out, [inp])  # output missing
    out.write_text("o")
    assert not is_stale(out, [inp])  # missing input ignored
    inp.write_text("i")
    os.utime(inp, (1000, 1000))
    os.utime(out, (2000, 2000))
    assert not is_stale(out, [inp])
    os.utime(inp, (3000, 3000))
    assert is_stale(out, [inp])


def test_mark_stage(tmp_path: Path) -> None:
    new_session(tmp_path, "T")
    s = mark_stage(tmp_path, "audio", "done")
    assert s.stages["audio"] == "done"
    assert load_session(tmp_path).stages["audio"] == "done"
    with pytest.raises(ValueError, match="unknown stage"):
        mark_stage(tmp_path, "bogus", "done")
