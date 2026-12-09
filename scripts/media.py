"""Wrappers around ffmpeg, ffprobe and whisper-cli (whisper.cpp).

Whisper interface verified against whisper.cpp examples/cli/cli.cpp:
`-of <stem>` makes outputs `<stem>.json|.srt|.txt` (extension appended to the
string); `-oj` writes `transcription[].offsets.{from,to}` in ms plus `.text`.
"""

from __future__ import annotations

import json
import subprocess
from collections import deque
from collections.abc import Callable
from pathlib import Path

from scripts.models import Segment
from scripts.session import replace_with_retry
from scripts.settings import Settings

_WHISPER_OUTPUTS = (".json", ".srt", ".txt")
# pythonw has no console. Without this, Windows opens a blank one for whisper-cli.
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

TAIL_LINES = 20


class ToolError(RuntimeError):
    """An external tool failed. The message carries the command and output tail."""

    def __init__(self, cmd: list[str], returncode: int | None, tail: list[str], note: str = ""):
        self.cmd = cmd
        self.returncode = returncode
        self.tail = tail
        head = f"{note}\n" if note else ""
        super().__init__(
            f"{head}command failed (exit {returncode}): {' '.join(cmd)}\n" + "\n".join(tail)
        )


def run_tool(cmd: list[str], on_line: Callable[[str], None] | None = None) -> None:
    """Run cmd, streaming merged stdout+stderr lines to on_line. Raise ToolError on failure."""
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_NO_WINDOW,
        )
    except FileNotFoundError as exc:
        name = Path(cmd[0]).name
        env = f"SCRIBE_{Path(cmd[0]).stem.upper().replace('-', '_')}"
        raise ToolError(
            cmd,
            None,
            [],
            note=(
                f"binary not found: {cmd[0]!r} ({name}). Install it, or set its path "
                f"via the {env} env var or settings.json."
            ),
        ) from exc
    tail: deque[str] = deque(maxlen=TAIL_LINES)
    stream = proc.stdout
    if stream is None:  # pragma: no cover - PIPE always set
        raise ToolError(cmd, None, [], note="no output pipe")
    with stream:
        for raw in stream:
            line = raw.rstrip()
            tail.append(line)
            if on_line is not None:
                on_line(line)
    code = proc.wait()
    if code != 0:
        raise ToolError(cmd, code, list(tail))


def extract_audio_cmd(settings: Settings, video: Path, wav: Path) -> list[str]:
    return [
        settings.ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-y",
        "-i",
        str(video),
        "-vn",
        "-ar",
        "16000",
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        str(wav),
    ]


def extract_audio(
    settings: Settings,
    video: Path,
    wav: Path,
    on_line: Callable[[str], None] | None = None,
) -> None:
    """Extract 16 kHz mono WAV atomically: write a .partial.wav, then replace."""
    partial = wav.with_name(wav.stem + ".partial.wav")
    cmd = extract_audio_cmd(settings, video, partial)
    try:
        run_tool(cmd, on_line)
        if not partial.is_file():
            raise ToolError(cmd, 0, [], note=f"ffmpeg exited 0 but wrote no {partial}")
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    # Extraction finished: if only the final rename fails (Windows file lock), keep the
    # partial so hours of work are not discarded.
    replace_with_retry(partial, wav)


def probe_duration(settings: Settings, path: Path) -> float:
    cmd = [
        settings.ffprobe,
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            creationflags=_NO_WINDOW,
        )
    except FileNotFoundError as exc:
        raise ToolError(
            cmd,
            None,
            [],
            note=(
                f"binary not found: {cmd[0]!r}. Set its path via the SCRIBE_FFPROBE "
                "env var or settings.json."
            ),
        ) from exc
    out = proc.stdout.strip()
    if proc.returncode != 0:
        raise ToolError(cmd, proc.returncode, (proc.stderr or out).splitlines()[-TAIL_LINES:])
    try:
        return float(out)
    except ValueError as exc:
        raise ToolError(cmd, proc.returncode, [out], note="unparseable ffprobe duration") from exc


def truncate_prompt(prompt: str, max_words: int = 150) -> str:
    """Collapse whitespace and keep at most max_words words (whisper caps ~224 tokens)."""
    return " ".join(prompt.split()[:max_words])


def whisper_cmd(
    settings: Settings, wav: Path, out_stem: Path, *, language: str, prompt: str
) -> list[str]:
    if not settings.whisper_model:
        raise ValueError(
            "No whisper model configured. Set SCRIBE_WHISPER_MODEL "
            "or whisper_model in settings.json."
        )
    cmd = [
        settings.whisper_cli,
        "-m",
        settings.whisper_model,
        "-f",
        str(wav),
        "-l",
        language,
        "-of",
        str(out_stem),
        "-oj",
        "-osrt",
        "-otxt",
        "--print-progress",
    ]
    text = truncate_prompt(prompt)
    if text:
        cmd += ["--prompt", text]
    if settings.vad_model:
        cmd += ["--vad", "-vm", settings.vad_model]
    return cmd


def transcribe(
    settings: Settings,
    wav: Path,
    out_stem: Path,
    *,
    language: str,
    prompt: str,
    on_line: Callable[[str], None] | None = None,
) -> list[str]:
    """Run whisper-cli. Returns warnings; raises ToolError if no JSON was written."""
    cmd = whisper_cmd(settings, wav, out_stem, language=language, prompt=prompt)
    warnings: list[str] = []
    if not settings.vad_model:
        warnings.append("VAD model not configured: long silences may produce hallucinated text")
    # Remove previous outputs so a run that writes nothing can't pass off old files as new.
    for ext in _WHISPER_OUTPUTS:
        (out_stem.parent / (out_stem.name + ext)).unlink(missing_ok=True)
    run_tool(cmd, on_line)
    # whisper appends ".json" to the stem string, so do not use with_suffix on dotted stems.
    json_path = out_stem.parent / (out_stem.name + ".json")
    if not json_path.is_file():
        raise ToolError(cmd, 0, [], note=f"whisper-cli exited 0 but wrote no {json_path}")
    return warnings


def parse_whisper_json(path: Path) -> list[Segment]:
    segments = []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        for item in data.get("transcription", []):
            text = str(item.get("text", "")).strip()
            if not text:
                continue
            offsets = item["offsets"]
            segments.append(Segment(offsets["from"] / 1000, offsets["to"] / 1000, text))
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"{path}: malformed whisper JSON ({exc})") from exc
    return sorted(segments, key=lambda s: s.start_s)
