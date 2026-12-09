"""Sequential, resumable processing of one session folder.

Stages run in order (audio -> transcribe -> render). A stage runs when its
output is stale relative to its inputs, when it is at or after `from_stage`,
or when `force` is set. `audio` runs only when `transcribe` needs a WAV.
Status is recorded in session.json after every stage so a crash can resume.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from scripts import media
from scripts.models import STAGES
from scripts.render import render_transcript_md
from scripts.session import (
    SessionPaths,
    atomic_write_text,
    is_stale,
    load_session,
    mark_stage,
    read_bookmarks,
    save_session,
    session_for_target,
)
from scripts.settings import Settings

# Warn when the transcript ends this much earlier than the audio (both limits must be exceeded).
_GAP_WARN_S = 120.0
_GAP_WARN_RATIO = 0.10


_SEGMENT_LINE = re.compile(r"^\[\d{2}:\d{2}:\d{2}\.\d{3} --> ")
_PROGRESS_LINE = re.compile(r"progress\s*=\s*\d{1,3}\s*%")


def _tool_lines(log: Callable[[str], None]) -> Callable[[str], None]:
    """Pass only transcript segments (live progress) and error lines from ffmpeg/whisper.

    Both tools print hundreds of diagnostic lines per run. Nothing is lost on failure:
    `run_tool` keeps the full tail of output for the ToolError message independently.
    """

    def keep(line: str) -> None:
        if (
            _SEGMENT_LINE.match(line)
            or _PROGRESS_LINE.search(line)
            or "error" in line.lower()
        ):
            log(line)

    return keep


class PipelineError(RuntimeError):
    """A precondition failed (no recording, live recording, ...)."""


@dataclass
class StageResult:
    stage: str
    ran: bool
    detail: str = ""
    warnings: list[str] = field(default_factory=list)


def resolve_target(target: Path) -> Path:
    """Session folder for a folder or an existing video. Imported videos count as finalized."""
    root = session_for_target(target)
    state = load_session(root)
    if Path(state.recording).is_absolute() and not state.finalized:
        state.finalized = True  # an existing file on disk is not being recorded by us
        save_session(root, state)
    return root


def run(
    root: Path,
    settings: Settings,
    *,
    from_stage: str | None = None,
    force: bool = False,
    log: Callable[[str], None] = print,
) -> list[StageResult]:
    if from_stage is not None and from_stage not in STAGES:
        raise ValueError(f"unknown stage {from_stage!r}; choose one of {', '.join(STAGES)}")
    state = load_session(root)
    paths = SessionPaths.from_state(root, state)
    if not state.finalized:
        raise PipelineError(
            f"{root} is still recording (session.json finalized=false); stop the recorder first"
        )
    if not paths.recording_path.is_file():
        raise PipelineError(f"recording not found: {paths.recording_path}")

    def forced(stage: str) -> bool:
        return (
            force
            or (from_stage is not None and STAGES.index(stage) >= STAGES.index(from_stage))
            # A stage that did not finish (failed, interrupted) re-runs even when a
            # partial output looks newer than its inputs.
            or state.stages.get(stage) != "done"
        )

    need_transcribe = forced("transcribe") or is_stale(
        paths.transcript_json, [paths.recording_path]
    )
    need_audio = need_transcribe and (
        forced("audio") or is_stale(paths.audio_wav, [paths.recording_path])
    )
    results: list[StageResult] = []

    def stage(name: str, needed: bool, body: Callable[[], StageResult]) -> None:
        if not needed:
            log(f"[{name}] up to date, skipping")
            results.append(StageResult(name, ran=False, detail="up to date"))
            return
        log(f"[{name}] running")
        mark_stage(root, name, "pending")
        try:
            result = body()
        except BaseException:
            mark_stage(root, name, "failed")
            log(f"[{name}] failed")
            raise
        mark_stage(root, name, "done")
        for w in result.warnings:
            log(f"[{name}] warning: {w}")
        log(f"[{name}] done {result.detail}".rstrip())
        results.append(result)

    def do_audio() -> StageResult:
        media.extract_audio(settings, paths.recording_path, paths.audio_wav, _tool_lines(log))
        return StageResult("audio", ran=True, detail=str(paths.audio_wav.name))

    def do_transcribe() -> StageResult:
        warnings = media.transcribe(
            settings,
            paths.audio_wav,
            paths.transcript_stem,
            language=state.language or settings.language,
            prompt=state.prompt,
            on_line=_tool_lines(log),
        )
        try:
            warnings = [*warnings, *_coverage_warnings(settings, paths)]
        except ValueError:
            paths.transcript_json.unlink(missing_ok=True)  # never render a broken transcript
            raise
        if not settings.keep_wav:
            paths.audio_wav.unlink(missing_ok=True)
        return StageResult("transcribe", ran=True, detail="transcript.json", warnings=warnings)

    stage("audio", need_audio, do_audio)
    stage("transcribe", need_transcribe, do_transcribe)

    # session.json is not an input: mark_stage rewrites it on every run. After a title
    # change, use `--from render`.
    need_render = forced("render") or is_stale(
        paths.transcript_md, [paths.transcript_json, paths.bookmarks]
    )

    def do_render() -> StageResult:
        segments = media.parse_whisper_json(paths.transcript_json)
        bookmarks = read_bookmarks(root)
        md = render_transcript_md(state.title, segments, bookmarks)
        atomic_write_text(paths.transcript_md, md)
        return StageResult(
            "render", ran=True, detail=f"{len(segments)} segments, {len(bookmarks)} slides"
        )

    stage("render", need_render, do_render)
    return results


def _coverage_warnings(settings: Settings, paths: SessionPaths) -> list[str]:
    """Flag a transcript that stops well before the audio does (whisper crash, silence loop)."""
    segments = media.parse_whisper_json(paths.transcript_json)
    source = paths.audio_wav if paths.audio_wav.is_file() else paths.recording_path
    try:
        duration = media.probe_duration(settings, source)
    except media.ToolError as exc:
        return [f"could not check transcript coverage: {exc}"]
    last_end = segments[-1].end_s if segments else 0.0
    gap = duration - last_end
    if gap > _GAP_WARN_S and gap > duration * _GAP_WARN_RATIO:
        return [
            f"transcript ends at {last_end:.0f}s but the audio runs {duration:.0f}s; "
            "check for a whisper failure or a long silent stretch"
        ]
    return []
