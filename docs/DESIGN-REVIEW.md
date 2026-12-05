# WebinarScribe — Design Review of the Original PRD

**Date:** 2026-12-04 · **Input:** [`PRD-original.md`](PRD-original.md) (treated as a design-approach recommendation, not hard requirements)
**Method:** four parallel reviews — architecture/stack (Opus), feasibility/adversarial (Sonnet), and an external fact-check (Sonnet, run twice independently; both runs agreed) — plus a portfolio-conventions scan.

## Verdict

**Adapt.** Keep the PRD's product idea and its local pipeline (ffmpeg → whisper.cpp Vulkan → llama-server, sequential on 8 GB VRAM). Change the stack, the notes token budget, the slide-trigger default, and add crash-recovery state.

| PRD decision | Disposition | Why |
|---|---|---|
| C# / .NET 8 / WPF single app | **Reject** | .NET 8 went out of support 2026-11-10. WPF can't run on the Mac you develop on. The portfolio has zero C# and is Python 3.12 + uv everywhere. |
| Local whisper.cpp + Vulkan + VAD | **Adopt** | Flags confirmed (`-otxt -osrt --prompt --vad -vm`). **But** there are no official Windows Vulkan binaries (v1.9.6), so add a `cmake -DGGML_VULKAN=1` build step. VAD model: `ggml-silero-v6.2.0.bin`. |
| llama-server, OpenAI-compatible API | **Adopt** | Official `win-vulkan-x64` prebuilts exist. The pipeline starts and stops the server itself (`-np 1`), so VRAM sequencing is enforced, not hoped for. Pin a known-good build because of RDNA2 Vulkan regressions. |
| ScreenRecorderLib capture | **Fallback only** | Maintained (v7.0.1), and the API names are confirmed (`TakeSnapshot`, `IsFragmentedMp4Enabled`, `RecorderApi.WindowsGraphicsCapture`). **But:** v7 has open fMP4 freeze/time-skew bugs (#374, #376); the package is a net48 C++/CLI x64-only asset, untested on .NET 10. |
| fMP4 *or* MKV + remux | **MKV + remux primary** | Crash-safe in practice. fMP4 is the path with the open bugs. |
| `bookmarks.json` array | **Adapt → `bookmarks.jsonl`** | Append-only and flushed per line, so a crash can't corrupt it. Names become `slide_0007_00-14-32.png` so two snaps in the same second don't overwrite each other. |
| LLM preserves slide image links | **Reject** | Place slides with code: each slide goes into the section whose time range contains it. No LLM rewriting of paths. |
| Map-reduce with 6k-token chunks in 8k context | **Reject** | Doesn't fit. 6k transcript + about 0.8k prompt + a 1–1.5k output budget is about 8.3k. A 4 h reduce input is 9–13k. |
| Ctrl+Click global mouse hook | **Reject** | Opens new tabs in Chrome/Teams/Zoom. Windows silently drops a low-level hook that exceeds `LowLevelHooksTimeout`. |
| F9 hotkey | **Adapt** | Use a less common chord (for example Ctrl+Alt+S) and show an error when registration fails. |
| Scene-change fallback (FR-5.2) | **Defer / likely reject** | youtube-notes `scripts/frames.py` records this approach as tried and dropped (2026-06-07) for poor output. |
| Per-app audio (FR-5.3) | **Adopt** | Comes free if OBS is the recorder. |

## Recommended architecture

**A Python processing pipeline (`scribe` CLI) plus a swappable recorder, joined by a pinned session-folder contract.**

```
recorder (OBS via obs-websocket  |  fallback: thin C# ScreenRecorderLib app)
        │ writes
        ▼
session folder  ── session.json (stage status, pause intervals, clock anchor)
                ├─ recording.mkv → recording.mp4
                ├─ bookmarks.jsonl
                └─ slides/slide_NNNN_HH-MM-SS.png
        │ read by
        ▼
scribe process <folder|mp4> [--from stage] [--force]
   audio → transcribe (whisper-cli -oj) → align slides → notes (llama-server) → render notes.md
```

- **The session folder is the one hard-to-undo decision.** Pin it first; the recorder can be swapped behind it.
- **The whole pipeline is buildable and testable on the Mac.** whisper.cpp uses Metal there and llama-server comes from Homebrew. Windows differs only in binary paths and the Vulkan backend.
- **Portfolio-consistent:** Python 3.12, uv, hatchling, ruff, pyright, pytest, typer, httpx/respx, and the `scripts/` package layout, matching youtube-notes and trading-analysis. It ports youtube-notes' ffmpeg audio extraction, whisper segment parsing, and `embed_frames_in_markdown`.

### Open decision: recorder

| Option | For | Against |
|---|---|---|
| **OBS Studio + `obsws-python` (recommended)** | Mature window capture, per-app audio, AMD hardware H.264, pause, and MKV auto-remux. Runs on the Mac too, so the controller is testable end to end. Python only. | OBS is a new external dependency to install and configure (a scene/profile). It has to be verified (see spike 1). |
| Thin C# recorder (ScreenRecorderLib v6.6.0, .NET 10, x64) | A self-contained single app. Native `TakeSnapshot`. | A second language. Runs and tests only on Windows. v7 fMP4 bugs, and .NET 10 compatibility is unproven. |

## Notes pipeline — token budget that fits

- **Chunk by real token count**, using llama-server `/tokenize`: about 3.5–4k transcript tokens per chunk (12–15 min), with one timestamp per minute instead of per SRT cue.
- **Map:** structured notes per chunk, output capped at about 700 tokens (`max_tokens` set explicitly).
- **Join** the chunk notes in order with code, not an LLM.
- **Reduce:** only over short per-chunk key-point lists, to write the executive summary and key concepts. Make it hierarchical (groups of 3–4) for 4 h sessions.
- **Slides:** short placeholders such as `[[SLIDE:7]]` if the model needs to see them, substituted after generation. Append any slide the model dropped, and generate the appendix gallery deterministically.
- **Models to benchmark on the RX 6600 XT:** Qwen3-8B Q4_K_M (default candidate), Qwen3-4B-Instruct-2507 (if you need 16k context), Qwen3.5-9B Q4_K_M (8k only). These come from blog posts, not benchmarks, so measure before committing.

## Requirements to add

1. **Session state and recovery:** `session.json` with per-stage status. Atomic writes (temp file + rename). Skip a stage only when its output is newer than its input. On start, finish any session not marked finalized.
2. **Capture reliability:**
   - Use the recorder's own clock, not a stopwatch, for slide timestamps, and record both elapsed and wall-clock time.
   - At Stop, compare audio and video duration against `ffprobe`.
   - Pin the audio device, show a live level meter, and alarm after 60 s of silence (the wrong output device gives you 3 h of nothing).
   - Warn when the captured window is minimized or closed.
   - Check free disk space before Start and during recording.
   - Set the bitrate explicitly.
3. **Whisper invocation:**
   - `-of <stem>` (otherwise you get `audio.wav.srt`), `-l <lang>` (no auto-detect on a music intro), `-mc 0`, and `-oj` JSON as the timing source.
   - Truncate the jargon prompt (it is capped at about 224 tokens).
   - Make the VAD model required, not optional.
   - Check the last SRT timestamp against the audio duration.
4. **Operability:** a rolling log file, and child processes that die with the parent (a Windows Job Object). Never process while recording.
5. **Fix the PRD's numbers:** a 4 h 16 kHz mono WAV is about 460 MB, not about 230 MB.

## MVP and milestones

The **MVP is the processing pipeline, not the recorder:** an existing MP4 (+ optional bookmarks) in, `transcript.srt` + `notes.md` with placed slides out.

1. Pin the session-folder schema and the test fixtures (a short clip, pause events, bookmarks). *(Mac)*
2. `scribe process`: ffmpeg → whisper-cli → slide alignment → transcript outputs. *(Mac, Metal)*
3. LLM notes: map → deterministic join → small reduce → render. *(Mac)*
4. Recorder: the OBS controller (start/pause/stop/snap/recover) or the C# fallback. *(Mac first if OBS, then Windows)*
5. Windows hardening: the Vulkan builds, a hotkey via `RegisterHotKey` (ctypes), the silence alarm, and a one-time benchmark on the RX 6600 XT.

## Spikes before committing (each about an hour, on the Windows PC)

1. **OBS clock:** record 60 s, pause 30 s, record 60 s. Does `GetRecordStatus.outputDuration` exclude the pause and match `ffprobe`? Does `SaveSourceScreenshot` produce a lossless PNG of the window source mid-recording?
2. **whisper.cpp Vulkan on gfx1032:** build with `-DGGML_VULKAN=1`, transcribe 10 min with large-v3-turbo + VAD, and record the speed and the VRAM peak.
3. **llama-server Vulkan:** test Qwen3-8B Q4_K_M at 8k and 16k context on the 6600 XT. Measure tokens/s and whether it fits (an RDNA2 Vulkan slowdown is reported in llama.cpp #30832).

## Sources

- .NET support policy: https://dotnet.microsoft.com/en-us/platform/support/policy/dotnet-core
- ScreenRecorderLib releases and issues #374 / #376: https://github.com/sskodje/ScreenRecorderLib
- whisper.cpp releases (no Vulkan Windows asset) and VAD: https://github.com/ggml-org/whisper.cpp
- llama.cpp releases (win-vulkan-x64) and #30832: https://github.com/ggml-org/llama.cpp
- LM Studio RDNA2 Vulkan regression: https://github.com/lmstudio-ai/lmstudio-bug-tracker/issues/1565
