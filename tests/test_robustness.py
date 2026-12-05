"""Regression tests for the 2026-12-04 correctness review (findings 1-6 + minor items)."""

import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from scripts import media, pipeline, session
from scripts.models import Bookmark, Segment
from scripts.render import render_transcript_md
from scripts.session import (
    append_bookmark,
    load_session,
    new_session,
    read_bookmarks,
    save_session,
    session_for_target,
)
from scripts.settings import Settings

FIXTURE = Path(__file__).parent / "fixtures" / "whisper_sample.json"
SETTINGS = Settings(whisper_model="/models/fake.bin")


# Finding 1: a stale transcript.json must not count as fresh output.
def test_transcribe_removes_old_outputs_before_running(tmp_path, monkeypatch):
    stem = tmp_path / "transcript"
    for ext in (".json", ".srt", ".txt"):
        (tmp_path / f"transcript{ext}").write_text("old")
    monkeypatch.setattr(media, "run_tool", lambda cmd, on_line=None: None)  # writes nothing
    with pytest.raises(media.ToolError, match="wrote no"):
        media.transcribe(SETTINGS, tmp_path / "a.wav", stem, language="en", prompt="")
    assert not any((tmp_path / f"transcript{ext}").exists() for ext in (".json", ".srt", ".txt"))


# Finding 2: resume honours stage status, and malformed JSON is a clean error.
@pytest.fixture
def finalized_session(tmp_path) -> Path:
    root = tmp_path / "s"
    state = new_session(root, "Demo")
    state.finalized = True
    save_session(root, state)
    (root / "recording.mp4").write_bytes(b"video")
    return root


def test_failed_transcribe_reruns_on_next_plain_run(finalized_session, monkeypatch):
    calls: list[str] = []

    def bad_transcribe(settings, wav, out_stem, **kw):
        calls.append("t")
        (out_stem.parent / (out_stem.name + ".json")).write_text('{"transcription": [{"te')
        return []

    monkeypatch.setattr(
        pipeline.media, "extract_audio", lambda s, v, w, on_line=None: w.write_bytes(b"R")
    )
    monkeypatch.setattr(pipeline.media, "transcribe", bad_transcribe)
    monkeypatch.setattr(pipeline.media, "probe_duration", lambda s, p: 1.0)
    with pytest.raises(ValueError, match="malformed whisper JSON"):
        pipeline.run(finalized_session, SETTINGS, log=lambda _: None)
    assert load_session(finalized_session).stages["transcribe"] == "failed"
    assert not (finalized_session / "transcript.json").exists()

    def good_transcribe(settings, wav, out_stem, **kw):
        calls.append("t")
        shutil.copy(FIXTURE, out_stem.parent / (out_stem.name + ".json"))
        return []

    monkeypatch.setattr(pipeline.media, "transcribe", good_transcribe)
    results = pipeline.run(finalized_session, SETTINGS, log=lambda _: None)
    assert calls == ["t", "t"]
    # the WAV from the failed run is reused, so audio does not re-extract
    assert [r.stage for r in results if r.ran] == ["transcribe", "render"]


def test_status_not_done_forces_rerun_even_if_output_is_newer(finalized_session, monkeypatch):
    shutil.copy(FIXTURE, finalized_session / "transcript.json")  # newer than recording
    state = load_session(finalized_session)
    state.stages["transcribe"] = "failed"
    save_session(finalized_session, state)
    ran: list[str] = []
    monkeypatch.setattr(
        pipeline.media, "extract_audio", lambda s, v, w, on_line=None: w.write_bytes(b"R")
    )
    monkeypatch.setattr(
        pipeline.media,
        "transcribe",
        lambda s, w, o, **k: (
            ran.append("t") or (shutil.copy(FIXTURE, o.parent / (o.name + ".json")) and [])
        ),
    )
    monkeypatch.setattr(pipeline.media, "probe_duration", lambda s, p: 1.0)
    pipeline.run(finalized_session, SETTINGS, log=lambda _: None)
    assert ran == ["t"]


def test_parse_whisper_json_malformed_is_value_error(tmp_path):
    p = tmp_path / "t.json"
    p.write_text(json.dumps({"transcription": [{"text": "hi"}]}))  # no offsets
    with pytest.raises(ValueError, match="malformed whisper JSON"):
        media.parse_whisper_json(p)
    p.write_text("{not json")
    with pytest.raises(ValueError, match="malformed whisper JSON"):
        media.parse_whisper_json(p)


# Finding 3: a torn last line must not corrupt the next appended bookmark.
def test_append_after_torn_line_keeps_new_bookmark(tmp_path):
    root = tmp_path / "s"
    root.mkdir()
    (root / "bookmarks.jsonl").write_text(
        '{"index":1,"elapsed_s":1.0,"file":"slides/a.png"}\n{"index":2,"ela'
    )
    append_bookmark(root, Bookmark(index=3, elapsed_s=9.0, file="slides/c.png"))
    with pytest.raises(ValueError, match="line 2"):
        read_bookmarks(root)  # the torn fragment is now a middle line: fail loudly...
    lines = (root / "bookmarks.jsonl").read_text().splitlines()
    assert json.loads(lines[-1])["index"] == 3  # ...but the new bookmark is intact


def test_read_bookmarks_rejects_wrong_types(tmp_path):
    root = tmp_path / "s"
    root.mkdir()
    (root / "bookmarks.jsonl").write_text(
        '{"index":"x","elapsed_s":1.0,"file":"a.png"}\n{"index":2,"elapsed_s":2.0,"file":"b.png"}\n'
    )
    with pytest.raises(ValueError, match="line 1"):
        read_bookmarks(root)


# Finding 4: two videos with the same stem must not share a session silently.
def test_same_stem_different_video_is_rejected(tmp_path):
    (tmp_path / "talk.mp4").write_bytes(b"a")
    (tmp_path / "talk.mkv").write_bytes(b"b")
    session_for_target(tmp_path / "talk.mp4")
    with pytest.raises(ValueError, match="already belongs to"):
        session_for_target(tmp_path / "talk.mkv")


# Finding 5: a locked target is retried, and a finished extraction is not thrown away.
def test_atomic_write_retries_permission_error(tmp_path, monkeypatch):
    real = Path.replace
    attempts = {"n": 0}

    def flaky(self, target):
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise PermissionError("locked")
        return real(self, target)

    monkeypatch.setattr(Path, "replace", flaky)
    monkeypatch.setattr(session, "_RETRY_DELAY_S", 0)
    session.atomic_write_text(tmp_path / "x.txt", "hi")
    assert (tmp_path / "x.txt").read_text() == "hi"


def test_extract_audio_keeps_partial_when_only_replace_fails(tmp_path, monkeypatch):
    def fake_run(cmd, on_line=None):
        Path(cmd[-1]).write_bytes(b"RIFF")

    monkeypatch.setattr(media, "run_tool", fake_run)
    monkeypatch.setattr(Path, "replace", lambda self, t: (_ for _ in ()).throw(PermissionError()))
    monkeypatch.setattr(session, "_RETRY_DELAY_S", 0)
    with pytest.raises(PermissionError):
        media.extract_audio(SETTINGS, tmp_path / "v.mp4", tmp_path / "a.wav")
    assert (tmp_path / "a.partial.wav").exists()


# Finding 6: a bare folder holding only a recording becomes a usable session.
def test_folder_with_only_recording_mkv(tmp_path):
    root = tmp_path / "manual"
    root.mkdir()
    (root / "recording.mkv").write_bytes(b"v")
    assert session_for_target(root) == root
    state = load_session(root)
    assert state.recording == "recording.mkv"
    assert state.finalized is True
    assert state.title == "manual"


# Minor: anchor label for recordings past 100 hours.
def test_anchor_label_past_100_hours():
    md = render_transcript_md("T", [Segment(360_000.0, 360_001.0, "late")], [])
    assert "## [100:00]" in md


def test_probe_duration_decodes_utf8(monkeypatch, tmp_path):
    seen = {}

    class P:
        returncode = 0
        stdout = "12.5\n"
        stderr = ""

    def fake_run(cmd, **kw):
        seen.update(kw)
        return P()

    monkeypatch.setattr(media.subprocess, "run", fake_run)
    assert media.probe_duration(replace(SETTINGS), tmp_path / "x.mp4") == 12.5
    assert seen.get("encoding") == "utf-8"


# Owner run 2026-12-04: a non-existent video path crashed with a traceback.
def test_missing_video_is_clean_error(tmp_path):
    with pytest.raises(ValueError, match="video not found"):
        session_for_target(tmp_path / "nope" / "Some Webinar.mp4")
    assert not (tmp_path / "nope").exists()  # nothing created


def test_cli_missing_video_no_traceback(tmp_path):
    from typer.testing import CliRunner

    from scripts.cli import app

    result = CliRunner().invoke(app, ["process", str(tmp_path / "missing.mp4")])
    assert result.exit_code == 1
    assert "video not found" in result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)
