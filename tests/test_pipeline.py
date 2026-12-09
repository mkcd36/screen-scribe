"""Pipeline orchestration: staleness, resumability, stage status, safety rules.

The external tools are faked; tests/test_media.py covers the real ffmpeg path.
"""

import json
import os
import shutil
from pathlib import Path

import pytest

from scripts import pipeline
from scripts.models import Bookmark
from scripts.session import append_bookmark, load_session, new_session, save_session
from scripts.settings import Settings

FIXTURE = Path(__file__).parent / "fixtures" / "whisper_sample.json"


def test_tool_lines_keep_whisper_progress():
    kept: list[str] = []
    keep = pipeline._tool_lines(kept.append)
    keep("whisper_print_progress_callback: progress =  15%")
    keep("frame=1 fps=0.0")
    assert kept == ["whisper_print_progress_callback: progress =  15%"]


class FakeTools:
    def __init__(self, duration: float = 30.0) -> None:
        self.calls: list[str] = []
        self.duration = duration

    def extract_audio(self, settings, video, wav, on_line=None):
        self.calls.append("audio")
        wav.write_bytes(b"RIFF")

    def transcribe(self, settings, wav, out_stem, *, language, prompt, on_line=None):
        self.calls.append("transcribe")
        shutil.copy(FIXTURE, out_stem.parent / (out_stem.name + ".json"))
        return []

    def probe_duration(self, settings, path):
        return self.duration


@pytest.fixture
def tools(monkeypatch):
    fake = FakeTools()
    monkeypatch.setattr(pipeline.media, "extract_audio", fake.extract_audio)
    monkeypatch.setattr(pipeline.media, "transcribe", fake.transcribe)
    monkeypatch.setattr(pipeline.media, "probe_duration", fake.probe_duration)
    return fake


@pytest.fixture
def session(tmp_path) -> Path:
    root = tmp_path / "2026-12-04_1830_Demo"
    state = new_session(root, "Demo")
    state.finalized = True
    save_session(root, state)
    (root / "recording.mp4").write_bytes(b"video")
    return root


SETTINGS = Settings(whisper_model="/models/fake.bin")


def _bump(path: Path, seconds: float = 5) -> None:
    st = path.stat()
    os.utime(path, (st.st_atime + seconds, st.st_mtime + seconds))


def test_first_run_runs_every_stage_and_marks_done(session, tools):
    results = pipeline.run(session, SETTINGS, log=lambda _: None)
    assert [r.stage for r in results if r.ran] == ["audio", "transcribe", "render"]
    assert tools.calls == ["audio", "transcribe"]
    assert load_session(session).stages == {
        "audio": "done",
        "transcribe": "done",
        "render": "done",
    }
    md = (session / "transcript.md").read_text()
    assert md.startswith("# Demo")


def test_wav_deleted_after_transcribe_unless_keep_wav(session, tools):
    pipeline.run(session, SETTINGS, log=lambda _: None)
    assert not (session / "audio.wav").exists()
    pipeline.run(session, Settings(whisper_model="x", keep_wav=True), force=True, log=print)
    assert (session / "audio.wav").exists()


def test_second_run_skips_everything(session, tools):
    pipeline.run(session, SETTINGS, log=lambda _: None)
    tools.calls.clear()
    results = pipeline.run(session, SETTINGS, log=lambda _: None)
    assert not any(r.ran for r in results)
    assert tools.calls == []


def test_new_bookmark_reruns_only_render(session, tools):
    pipeline.run(session, SETTINGS, log=lambda _: None)
    tools.calls.clear()
    append_bookmark(
        session, Bookmark(index=1, elapsed_s=4.0, file="slides/slide_0001_00-00-04.png")
    )
    _bump(session / "bookmarks.jsonl")
    results = pipeline.run(session, SETTINGS, log=lambda _: None)
    assert [r.stage for r in results if r.ran] == ["render"]
    assert tools.calls == []
    assert "slide_0001_00-00-04.png" in (session / "transcript.md").read_text()


def test_from_stage_forces_that_stage_and_later(session, tools):
    pipeline.run(session, SETTINGS, log=lambda _: None)
    tools.calls.clear()
    results = pipeline.run(session, SETTINGS, from_stage="transcribe", log=lambda _: None)
    assert [r.stage for r in results if r.ran] == ["audio", "transcribe", "render"]
    # audio re-runs only because transcribe needs the (deleted) wav
    assert tools.calls == ["audio", "transcribe"]


def test_unknown_from_stage_rejected(session, tools):
    with pytest.raises(ValueError, match="unknown stage"):
        pipeline.run(session, SETTINGS, from_stage="notes", log=lambda _: None)


def test_failure_marks_stage_failed_and_reraises(session, tools, monkeypatch):
    def boom(*a, **k):
        raise pipeline.media.ToolError(["whisper-cli"], 1, ["vulkan error"])

    monkeypatch.setattr(pipeline.media, "transcribe", boom)
    with pytest.raises(pipeline.media.ToolError):
        pipeline.run(session, SETTINGS, log=lambda _: None)
    stages = load_session(session).stages
    assert stages["audio"] == "done"
    assert stages["transcribe"] == "failed"
    assert stages["render"] == "pending"


def test_refuses_live_recording(session, tools):
    state = load_session(session)
    state.finalized = False
    save_session(session, state)
    with pytest.raises(pipeline.PipelineError, match="still recording"):
        pipeline.run(session, SETTINGS, log=lambda _: None)


def test_missing_recording_is_a_clear_error(session, tools):
    (session / "recording.mp4").unlink()
    with pytest.raises(pipeline.PipelineError, match="recording not found"):
        pipeline.run(session, SETTINGS, log=lambda _: None)


def test_short_transcript_warns(session, tools):
    tools.duration = 3600.0  # fixture transcript ends after a few seconds
    logs: list[str] = []
    results = pipeline.run(session, SETTINGS, log=logs.append)
    transcribe = next(r for r in results if r.stage == "transcribe")
    assert any("ends at" in w for w in transcribe.warnings)


def test_imported_mp4_is_processed_in_sibling_folder(tmp_path, tools):
    video = tmp_path / "Some Webinar.mp4"
    video.write_bytes(b"video")
    root = pipeline.resolve_target(video)
    assert root == tmp_path / "Some Webinar.scribe"
    pipeline.run(root, SETTINGS, log=lambda _: None)
    assert (root / "transcript.md").exists()
    assert video.exists()  # never moved or copied
    assert json.loads((root / "session.json").read_text())["finalized"] is True


TOOL_NOISE = [
    "whisper_init_from_file_with_params_no_state: loading model",
    "ggml_metal_init: found device: Apple M2",
    "  Stream #0:0(und): Audio: aac (LC), 48000 Hz, stereo",
    "[00:00:00.000 --> 00:00:02.690]   Welcome to the training.",
    "error: failed to open 'model.bin'",
]


def test_tool_output_is_filtered_to_transcript_lines_and_errors(session, monkeypatch):
    # Seen live: whisper and ffmpeg print hundreds of diagnostic lines per run.
    def noisy_audio(settings, video, wav, on_line=None):
        assert on_line is not None
        for line in TOOL_NOISE:
            on_line(line)
        wav.write_bytes(b"RIFF")

    def noisy_transcribe(settings, wav, out_stem, *, language, prompt, on_line=None):
        assert on_line is not None
        for line in TOOL_NOISE:
            on_line(line)
        shutil.copy(FIXTURE, out_stem.parent / (out_stem.name + ".json"))
        return []

    monkeypatch.setattr(pipeline.media, "extract_audio", noisy_audio)
    monkeypatch.setattr(pipeline.media, "transcribe", noisy_transcribe)
    monkeypatch.setattr(pipeline.media, "probe_duration", lambda settings, path: 30.0)
    seen: list[str] = []
    pipeline.run(session, SETTINGS, log=seen.append)
    assert not [s for s in seen if "ggml_metal" in s or "whisper_init" in s or "Stream #" in s]
    # Both fake tools print the same lines, so each kept line appears once per tool.
    assert seen.count("[00:00:00.000 --> 00:00:02.690]   Welcome to the training.") == 2
    assert seen.count("error: failed to open 'model.bin'") == 2
