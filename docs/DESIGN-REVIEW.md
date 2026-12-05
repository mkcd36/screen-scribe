# WebinarScribe — Design Review of the Original PRD

**Date:** 2026-12-04 · **Input:** [`PRD-original.md`](PRD-original.md) (treated as a design-approach recommendation, not hard requirements)
**Method:** four parallel reviews — architecture/stack (Opus), feasibility/adversarial (Sonnet), and an external fact-check (Sonnet, run twice independently; both runs agreed) — plus a portfolio-conventions scan, KV-cache sizing from each model's `config.json`, and owner decisions recorded below.

## Owner decisions (2026-12-04)

1. **Core product = recording + transcript + screenshots, kept in sync by timestamp.** LLM study notes are **optional and deferred**; the owner can generate notes with any LLM from the core outputs.
2. **No transcript slicing.** If local notes are ever built, they come from a single pass over the whole transcript (see the appendix).
3. **Python pipeline, recorder swappable behind a session-folder contract.**
4. **Recorder: OBS Studio + `obsws-python`.** OBS is the visible UI; `scribe record` drives it from the terminal, with a global snap hotkey on Windows.

## Verdict

**Adapt.** Keep the PRD's product idea and its local transcription (ffmpeg → whisper.cpp Vulkan). Change the stack, the slide-trigger default, and how slides are placed. Add crash-recovery state, and add an LLM-ready `transcript.md` in place of mandatory notes.

| PRD decision | Disposition | Why |
|---|---|---|
| C# / .NET 8 / WPF single app | **Reject** | .NET 8 went out of support on 2026-11-10. WPF can't run on the Mac you develop on. The portfolio has zero C# and is Python 3.12 + uv everywhere. |
| Local whisper.cpp + Vulkan + VAD | **Adopt** | Flags confirmed (`-otxt -osrt -oj --prompt --vad -vm`). There are no official Windows Vulkan binaries (v1.9.6), so you build them with `-DGGML_VULKAN=1`. The VAD model is `ggml-silero-v6.2.0.bin`. |
| ScreenRecorderLib capture | **Fallback only** | Maintained (v7.0.1), and the API names are confirmed. v7 has open fMP4 freeze and time-skew bugs (#374, #376). It is a net48 C++/CLI x64-only package, untested on .NET 10. |
| fMP4 *or* MKV + remux | **MKV + remux primary** | Crash-safe in practice; fMP4 is the path with the open bugs. |
| `bookmarks.json` array | **Adapt → `bookmarks.jsonl`** | Append-only and flushed per line, so it survives a crash. Names become `slide_0007_00-14-32.png` so two snaps in the same second don't collide. |
| LLM keeps the slide links | **Reject** | Code places slides by timestamp. |
| Mandatory LLM notes (Step C) | **Defer → optional phase** | Owner decision 1. Replaced in the MVP by a deterministic `transcript.md`. |
| Map-reduce over 6k-token chunks | **Reject** | Owner decision 2. The PRD's numbers also don't fit 8k. |
| Ctrl+Click global mouse hook | **Reject** | Opens new tabs in Chrome/Teams/Zoom. Windows silently drops a hook that exceeds `LowLevelHooksTimeout`. |
| F9 hotkey | **Adapt** | Use a less common chord (for example Ctrl+Alt+S) and show an error when registration fails. |
| Scene-change fallback (FR-5.2) | **Defer / likely reject** | youtube-notes `scripts/frames.py` records this approach as tried and dropped for poor output (2026-06-07). |
| Per-app audio (FR-5.3) | **Adopt** | Comes free if OBS is the recorder. |

## Architecture

```
recorder (OBS via obs-websocket  |  fallback: thin C# ScreenRecorderLib app)
        │ writes
        ▼
session folder ── session.json      (schema version, stage status, pause intervals, clock anchor)
               ├─ recording.mkv → recording.mp4
               ├─ bookmarks.jsonl   (one line per snap: index, elapsed s, wall clock, file, note)
               └─ slides/slide_NNNN_HH-MM-SS.png
        │ read by
        ▼
scribe process <folder|mp4> [--from stage] [--force]
   audio (ffmpeg → 16 kHz mono WAV)
   → transcribe (whisper-cli → transcript.srt / .txt / .json)
   → align (slides ↔ transcript segments by time)
   → render (transcript.md: minute anchors + embedded slides)
   [→ notes: optional, deferred]
```

- **The session folder is the one hard-to-undo decision.** It carries a `schema_version`; the recorder can be swapped behind it.
- **The pipeline is buildable and testable on the Mac.** whisper.cpp runs there with Metal (`brew install whisper-cpp`). Windows differs only in binary paths and the Vulkan backend.
- **Portfolio-consistent:** Python 3.12, uv, hatchling, ruff, pyright, pytest, typer, and the `scripts/` package layout. It ports youtube-notes' ffmpeg extraction, whisper segment parsing, and frame embedding.

### Core outputs per session

| File | Producer | Purpose |
|---|---|---|
| `recording.mp4` | recorder | the video |
| `slides/*.png` + `bookmarks.jsonl` | recorder | screenshots and their timestamps |
| `transcript.srt` / `.txt` / `.json` | whisper-cli | the raw transcript (`.json` gives segment timing) |
| **`transcript.md`** | `render` stage (code, no LLM) | **an LLM-ready combined view:** `## [HH:MM]` anchor per minute, transcript text, and each slide embedded at its timestamp. Drop the folder into any LLM to get notes. |

### Recorder decision: OBS + Python (owner decision 2026-12-04)

| Option | For | Against |
|---|---|---|
| **OBS Studio + `obsws-python` (recommended)** | Mature window capture, per-app audio, AMD hardware H.264, pause, and MKV auto-remux. Runs on the Mac too. Python only. | A new external dependency to install and configure (a scene/profile). Verify it with spike 1. |
| Thin C# recorder (ScreenRecorderLib v6.6.0, .NET 10, x64) | A self-contained single app with native `TakeSnapshot`. | A second language; runs and tests only on Windows. v7 fMP4 bugs, and .NET 10 compatibility is unproven. |

## Requirements to add

1. **Session state and recovery:**
   - `session.json` with per-stage status.
   - Atomic writes (temp file + rename).
   - A stage is skipped only when its output is newer than its inputs.
   - On start, finish any session not marked finalized.
2. **Capture reliability:**
   - Use the recorder's clock, not a stopwatch, for slide timestamps, and record both elapsed and wall-clock time.
   - At Stop, compare audio and video duration against `ffprobe`.
   - Pin the audio device, show a live level meter, and alarm after 60 s of silence.
   - Warn when the captured window is minimized or closed.
   - Check free disk space before Start and during recording.
   - Set the bitrate explicitly.
3. **Whisper invocation:**
   - Pass `-of <stem>` (otherwise outputs are named `audio.wav.srt`), `-l <lang>`, and `-oj` JSON as the timing source.
   - Truncate the jargon prompt (it is capped at about 224 tokens).
   - The VAD model is required when it is configured. Without it, log a warning; the run continues.
   - Check the last segment's end time against the audio duration.
4. **Operability:**
   - A rolling log file.
   - Child processes terminated when the pipeline is cancelled (a Windows Job Object later).
   - Never process while recording.
5. **Fix the PRD's numbers:** a 4 h 16 kHz mono WAV is about 460 MB, not about 230 MB.

## MVP and milestones

1. **Session schema + fixtures**: `session.json` and `bookmarks.jsonl` models, atomic I/O, and slide naming. *(Mac)*
2. **`scribe process`**: ffmpeg → whisper-cli → align → `transcript.md`, with idempotent and resumable stages. *(Mac)*
3. **Recorder (OBS)**: `scribe record` / `scribe recover`: start, pause, stop, snapshot hotkey (Ctrl+Alt+S), and crash recovery.
4. **Windows hardening**: the whisper Vulkan build, the silence alarm, the disk-space check, and Job Object child cleanup.
5. *(Optional)* **Local LLM notes**: see the appendix.

## Spikes before committing (about an hour each, on the Windows PC)

1. **OBS clock and screenshots:** record 60 s, pause 30 s, record 60 s. Does `GetRecordStatus.outputDuration` exclude the pause and match `ffprobe`? Does `SaveSourceScreenshot` produce a lossless PNG of the window source mid-recording?
   - **Answered on macOS, OBS 33.0.1 (2026-12-04):**
     - `outputDuration` **excludes paused time.** Two snaps 36 s apart by the wall clock, across a 20 s pause, were 16.0 s apart on OBS's clock, and the video was 33.7 s (ffprobe) for about 54 s of wall time. Slide times are therefore already positions in the video, with no correction needed.
     - `pause_intervals` in `session.json` are wall-clock seconds from Start, kept for reference only. Never subtract them from slide times.
     - `SaveSourceScreenshot` wrote full-resolution 1920×1080 PNGs mid-recording.
     - **Pause needs a recording encoder of its own:** in Simple mode with Recording Quality "Same as stream", OBS answers PauseRecord with success but keeps recording. `scribe record` now checks the pause took effect.
     - Desktop audio was captured, and whisper (`base.en`, Metal) transcribed a 27 s spoken clip almost word for word in about a second.
     - **Re-checked on Windows, OBS 33, AMD encoder, Simple output, recording quality Small, MKV (2026-12-04).** Wall clock 150.2 s with a 30.0 s pause (60.1–90.1). OBS `outputDuration` stayed at 59.7 s through the pause and finished at 119.8 s. ffprobe of `recording.mp4` is 119.9 s. The paused half-minute is not in the file. Two snaps landed at 29.6 s and 89.7 s on OBS's clock. The scene was empty, so the PNGs are blank.
2. **whisper.cpp Vulkan on gfx1032:** build with `-DGGML_VULKAN=1`, transcribe 10 min with large-v3-turbo + VAD, and record the speed and the VRAM peak.
   - **Toolchain passed (2026-12-04), 10-minute timing still open.** The first configure stopped at `LNK1181` because the 10.0.26100 installer rolled `kernel32.lib` back after its ARM64 redistributable failed (`0x80070643`) while winget reported success. Reinstalling that same kit with only `OptionId.DesktopCPPx64` and `OptionId.DesktopCPPx86` exited 0 and restored `Lib\10.0.26100.0\um\x64\kernel32.lib`. SDK 22621 was not installed.
   - v1.9.6 (`96ec4d9`) configured with `-DGGML_VULKAN=1` (CMake 4.4.4 warned about `cmake_minimum_required` below 3.10; the build continued) and produced `build\bin\Release\whisper-cli.exe`. `samples\jfk.wav` (11 s) transcribed on the RX 6600 XT: `ggml_vulkan` named `AMD Radeon RX 6600 XT (AMD proprietary driver)`, `use gpu = 1`, total time 7.2 s.
   - **10-minute run (2026-12-04):** first 10:00 of a local course video, large-v3-turbo plus the VAD model. `scribe process` finished in 37.2 s wall clock (about 16× realtime), 71 segments, transcript through 00:10:00. Dedicated GPU memory on the discrete adapter peaked at 4,823 MB (about 4.8 GB of 8 GB), up from about 2.9 GB before the model loaded. No slides in this run.
   - Confirmed on the target PC: CMake 4.4.4, OBS 33.0.3, Vulkan SDK 1.4.363.0, Build Tools 17.14.45 (MSVC 14.44.35207). large-v3-turbo measured 1,624,555,275 bytes. The README pins `--branch v1.9.6`.

---

## Appendix — optional local LLM notes (deferred)

Kept so the phase can start without redoing the research.

**Single pass, no slicing.** Speech is about 12k tokens per hour, so a 4 h session needs about 57k context with prompt and output; run at **64k**. KV cache at 64k (q8_0), computed from each model's `config.json`:

| Model | Licence | KV @64k q8 | Weights (Q4) | Total, roughly | Fits 8 GB? |
|---|---|---|---|---|---|
| Qwen3.5-9B (8 full-attention + 24 linear layers) | Apache 2.0 | 1.1 GB | ~5.5 GB | ~7.3 GB | Yes, tight |
| IBM Granite 4.0-H-Tiny (7B MoE, about 1B active; 4 attention + 36 Mamba layers) | Apache 2.0 | 0.3 GB | ~4.2 GB | ~5.2 GB | Yes, most headroom |
| NVIDIA Nemotron Nano 9B v2 (4 attention + Mamba2) | NVIDIA Open Model | 0.6 GB | ~5.5 GB | ~6.8 GB | Yes |
| Llama 3.2 3B | Llama | 4.0 GB | ~2.0 GB | ~6.7 GB | Barely; weakest |
| Llama 3.1 8B / Phi-4-mini / Ministral 3 8B / Qwen3-8B | various | 4.6–5.0 GB | 2.5–5 GB | 7.5–10 GB | No |

- **Model choice:** run a bake-off on one real 3 h transcript. Score each model on coverage, VRAM peak, speed, and a read of the notes.
- **Settings:** `-c 65536 -ctk q8_0 -ctv q8_0 -fa on -np 1`. Not yet verified: quantized KV + flash attention on Vulkan.
- **Over budget:** use `--no-kv-offload`; never chunk.
- **Vulkan support:** Vulkan ops for these architectures are merged in llama.cpp (GATED_DELTA_NET #20334; SSM_SCAN #32162, #32916).
- **Quality without slicing:**
  - Two calls on the same cached prefix: an outline with time ranges, then the notes.
  - `max_tokens` of about 8k.
  - A deterministic coverage check that every 15-minute window is cited.
  - Code places the slides.

## Sources

- .NET support policy: https://dotnet.microsoft.com/en-us/platform/support/policy/dotnet-core
- ScreenRecorderLib releases and issues #374 / #376: https://github.com/sskodje/ScreenRecorderLib
- whisper.cpp releases (no Vulkan Windows asset) and VAD: https://github.com/ggml-org/whisper.cpp
- llama.cpp releases, #20334, #32162, #32916, #30832: https://github.com/ggml-org/llama.cpp
- Model configs: huggingface.co/{Qwen/Qwen3.5-9B, ibm-granite/granite-4.0-h-tiny, nvidia/NVIDIA-Nemotron-Nano-9B-v2, unsloth/Llama-3.2-3B-Instruct}
