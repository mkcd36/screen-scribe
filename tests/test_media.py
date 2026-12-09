# ruff: noqa: S603, S607
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from scripts import media
from scripts.media import ToolError
from scripts.models import Segment
from scripts.settings import Settings

FIXTURE = Path(__file__).parent / "fixtures" / "whisper_sample.json"
S = Settings(ffmpeg="FF", ffprobe="FP", whisper_cli="WC", whisper_model="M.bin")


def test_run_tool_does_not_open_a_console_window(monkeypatch):
    seen: dict = {}

    class _Stream:
        def __iter__(self):
            return iter(["ok\n"])

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class _Proc:
        stdout = _Stream()

        def wait(self) -> int:
            return 0

    def fake_popen(cmd, **kwargs):
        seen["cmd"] = cmd
        seen.update(kwargs)
        return _Proc()

    monkeypatch.setattr(media.subprocess, "Popen", fake_popen)
    media.run_tool(["whisper-cli"])
    if sys.platform == "win32":
        assert seen["creationflags"] & subprocess.CREATE_NO_WINDOW
    else:
        assert seen.get("creationflags", 0) == 0


def test_run_tool_streams_lines():
    lines: list[str] = []
    code = "import sys; print('a'); print('b', file=sys.stderr)"
    media.run_tool([sys.executable, "-c", code], lines.append)
    assert sorted(lines) == ["a", "b"]


def test_run_tool_nonzero_raises_with_tail():
    code = "import sys; print('boom'); sys.exit(3)"
    with pytest.raises(ToolError) as ei:
        media.run_tool([sys.executable, "-c", code])
    assert ei.value.returncode == 3
    assert ei.value.tail == ["boom"]
    assert "boom" in str(ei.value)
    assert "exit 3" in str(ei.value)


def test_run_tool_tail_is_last_20():
    code = "[print(i) for i in range(50)]; raise SystemExit(1)"
    with pytest.raises(ToolError) as ei:
        media.run_tool([sys.executable, "-c", code])
    assert ei.value.tail == [str(i) for i in range(30, 50)]


def test_run_tool_missing_binary_names_env():
    with pytest.raises(ToolError) as ei:
        media.run_tool(["nope-bin"])
    assert "SCRIBE_NOPE_BIN" in str(ei.value)
    assert "settings.json" in str(ei.value)


def test_extract_audio_cmd():
    assert media.extract_audio_cmd(S, Path("v.mp4"), Path("a.wav")) == [
        "FF", "-hide_banner", "-nostdin", "-y", "-i", "v.mp4", "-vn", "-ar", "16000", "-ac", "1",
        "-c:a", "pcm_s16le", "a.wav",
    ]  # fmt: skip


def test_extract_audio_cleans_partial_on_failure(tmp_path):
    false_bin = shutil.which("false")
    assert false_bin is not None
    bad = replace(S, ffmpeg=false_bin)  # exits 1
    wav = tmp_path / "a.wav"
    with pytest.raises(ToolError):
        media.extract_audio(bad, tmp_path / "v.mp4", wav)
    assert list(tmp_path.iterdir()) == []


def test_extract_audio_tool_exit_zero_without_output_is_tool_error(tmp_path):
    true_bin = shutil.which("true")
    assert true_bin is not None
    with pytest.raises(ToolError, match="wrote no"):
        media.extract_audio(replace(S, ffmpeg=true_bin), tmp_path / "v.mp4", tmp_path / "a.wav")
    assert list(tmp_path.iterdir()) == []


def test_truncate_prompt():
    assert media.truncate_prompt("  a \n b\tc ") == "a b c"
    assert media.truncate_prompt("w " * 200) == " ".join(["w"] * 150)
    assert media.truncate_prompt("a b c", max_words=2) == "a b"
    assert media.truncate_prompt("   ") == ""


def test_whisper_cmd_prints_progress():
    cmd = media.whisper_cmd(S, Path("a.wav"), Path("out/x"), language="en", prompt="")
    assert "--print-progress" in cmd


def test_whisper_cmd_minimal():
    cmd = media.whisper_cmd(S, Path("a.wav"), Path("out/x"), language="en", prompt="")
    assert cmd == [
        "WC", "-m", "M.bin", "-f", "a.wav", "-l", "en", "-of", str(Path("out/x")),
        "-oj", "-osrt", "-otxt", "--print-progress",
    ]  # fmt: skip


def test_whisper_cmd_prompt_and_vad():
    s = replace(S, vad_model="V.bin")
    cmd = media.whisper_cmd(s, Path("a.wav"), Path("x"), language="de", prompt=" k8s  helm ")
    assert cmd[-5:] == ["--prompt", "k8s helm", "--vad", "-vm", "V.bin"]
    assert cmd[cmd.index("-l") + 1] == "de"


def test_whisper_cmd_requires_model():
    with pytest.raises(ValueError, match="SCRIBE_WHISPER_MODEL"):
        media.whisper_cmd(
            replace(S, whisper_model=""), Path("a.wav"), Path("x"), language="en", prompt=""
        )


def test_transcribe_warns_without_vad_and_errors_without_json(tmp_path):
    fake = replace(S, whisper_cli=sys.executable)  # exits 2 on unknown args
    with pytest.raises(ToolError):
        media.transcribe(fake, tmp_path / "a.wav", tmp_path / "x", language="en", prompt="")


def test_transcribe_missing_json(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "run_tool", lambda cmd, on_line=None: None)
    with pytest.raises(ToolError, match="wrote no"):
        media.transcribe(S, tmp_path / "a.wav", tmp_path / "x", language="en", prompt="")


def test_transcribe_returns_vad_warning(tmp_path, monkeypatch):
    monkeypatch.setattr(
        media, "run_tool", lambda cmd, on_line=None: (tmp_path / "x.json").write_text("{}")
    )
    w = media.transcribe(S, tmp_path / "a.wav", tmp_path / "x", language="en", prompt="")
    assert len(w) == 1
    assert "VAD" in w[0]
    w = media.transcribe(
        replace(S, vad_model="V"), tmp_path / "a.wav", tmp_path / "x", language="en", prompt=""
    )
    assert w == []


def test_parse_whisper_json():
    assert media.parse_whisper_json(FIXTURE) == [
        Segment(0.0, 3.5, "Welcome to the webinar."),
        Segment(3.5, 6.0, "Second segment, listed first on purpose."),
    ]


needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg missing"
)


@needs_ffmpeg
def test_extract_audio_real_ffmpeg(tmp_path):
    mp4 = tmp_path / "t.mp4"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
         "-c:a", "aac", str(mp4)],
        check=True, capture_output=True,
    )  # fmt: skip
    wav = tmp_path / "a.wav"
    settings = Settings()
    media.extract_audio(settings, mp4, wav)
    assert abs(media.probe_duration(settings, wav) - 3.0) <= 0.1
    assert not (tmp_path / "a.partial.wav").exists()


@needs_ffmpeg
def test_probe_duration_errors(tmp_path):
    bad = tmp_path / "x.txt"
    bad.write_text("not media")
    with pytest.raises(ToolError):
        media.probe_duration(Settings(), bad)


@pytest.mark.skipif(
    shutil.which("whisper-cli") is None or not os.environ.get("SCRIBE_WHISPER_MODEL"),
    reason="whisper-cli or SCRIBE_WHISPER_MODEL missing",
)
def test_transcribe_real_whisper(tmp_path):
    from scripts.settings import load_settings

    settings = load_settings()
    wav = tmp_path / "a.wav"
    subprocess.run(
        [settings.ffmpeg, "-nostdin", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
         "-ar", "16000", "-ac", "1", str(wav)],
        check=True, capture_output=True,
    )  # fmt: skip
    media.transcribe(settings, wav, tmp_path / "out", language="en", prompt="")
    media.parse_whisper_json(tmp_path / "out.json")
