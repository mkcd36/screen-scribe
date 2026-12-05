# Product Requirements Document (PRD): WebinarScribe (Windows)

## 1. Executive Summary
**WebinarScribe** is a lightweight, 100% local Windows desktop application designed to record long-form educational and training webinars (typically 2+ hours) and automatically generate accurate transcripts, timestamped slide captures, and structured Markdown study notes using local GPU-accelerated AI.

Unlike meeting recorders (which optimize for two-way mic echo cancellation and action items), WebinarScribe is optimized for **one-way instructional content**: clean window/screen capture, system audio loopback, crash-safe long recordings, active slide bookmarking, domain-specific jargon accuracy, and sequential GPU processing tailored to 8 GB VRAM AMD GPUs via Vulkan.

---

## 2. Target Environment & Hardware Constraints
The application must run smoothly on the following reference machine without requiring CUDA or AMD ROCm:
*   **OS:** Windows 10 / 11 (64-bit)
*   **CPU:** AMD Ryzen 7 5800 (8 cores / 16 threads)
*   **GPU:** AMD Radeon RX 6600 XT (8 GB VRAM, RDNA 2 / `gfx1032`)
*   **GPU Acceleration Strategy:** **Vulkan only** (via `whisper.cpp` Vulkan build and `llama-server` / LM Studio Vulkan backend).
*   **VRAM Constraint (Critical):** Because the GPU has 8 GB VRAM, **recording, transcription, and LLM summarization MUST run sequentially**, never concurrently, so each stage releases VRAM before the next begins.
*   **Long-Session Profile:** Designed for 2–4 hour webinars (~1–3 GB video, ~230 MB temp WAV, ~20k–35k transcript tokens).

---

## 3. Recommended Tech Stack
Chosen for rapid development, native Windows API access, and clean CLI compilation (`dotnet build`) with Claude Code:
*   **UI & App Shell:** C# / .NET 8 (WPF — chosen over WinUI 3 to avoid MSIX packaging friction and ensure clean `dotnet build` / `dotnet run` workflows).
*   **Video, Audio & Snapshot Capture:** [`ScreenRecorderLib`](https://github.com/sskodje/ScreenRecorderLib) (NuGet) — wraps Windows Graphics Capture (WGC), WASAPI Loopback, Media Foundation H.264 hardware encoding, and live snapshot capture.
*   **Win32 Native Hooks:**
    *   `SetThreadExecutionState` (sleep/display lock prevention while recording).
    *   `WH_MOUSE_LL` / `RegisterHotKey` (global modifier-click and hotkey screenshot capture).
*   **Audio Extraction, Remuxing & Optional Slide Detection:** `ffmpeg.exe` (invoked via `System.Diagnostics.Process`).
*   **Local Transcription (STT):** `whisper-cli.exe` (compiled from `whisper.cpp` with `-DGGML_VULKAN=ON`) using `ggml-large-v3-turbo.bin` + VAD.
*   **Local LLM Notes:** OpenAI-compatible HTTP REST API (`POST /v1/chat/completions`) targeting a local Vulkan-backed server (`llama-server` or LM Studio on `http://localhost:8080` or `http://localhost:1234`).
*   **Configuration:** Local JSON file (`%AppData%\WebinarScribe\settings.json`).

---

## 4. Reference GitHub Repositories
Use these repositories for direct dependencies, CLI builds, and implementation patterns:

### Core Dependencies & Local AI Engines
*   **[sskodje/ScreenRecorderLib](https://github.com/sskodje/ScreenRecorderLib)** *(C# / C++ NuGet)* — Primary capture library for WGC window/monitor recording, WASAPI loopback, `fMP4` crash-safe output, and live snapshot capture. Check its sample WPF app for API usage.
*   **[ggml-org/whisper.cpp](https://github.com/ggml-org/whisper.cpp)** *(C/C++ + Vulkan)* — Local STT engine. Build with `-DGGML_VULKAN=ON` for RX 6600 XT acceleration; reference CLI flags for `-otxt`, `-osrt`, `--prompt`, and `--vad`.
*   **[ggml-org/llama.cpp](https://github.com/ggml-org/llama.cpp)** *(C/C++ + Vulkan)* — Local LLM backend (`llama-server`) exposing an OpenAI-compatible `/v1/chat/completions` endpoint with Vulkan GPU support.

### Windows Capture & Audio Architecture References
*   **[priyanshuchawda/screen-recorder](https://github.com/priyanshuchawda/screen-recorder)** *(C++20)* — Reference for Windows anti-ducking, monotonic timestamp rebasing across Pause/Resume, and `.partial.mp4` crash recovery.
*   **[camstudio-recorder/camstudio-screen-recorder](https://github.com/camstudio-recorder/camstudio-screen-recorder)** *(C# / C++)* — Reference for long-duration WASAPI audio drift correction and resampling (`WASAPICapture.cpp`, `AudioManager.cpp`).
*   **[mmozeiko/wcap](https://github.com/mmozeiko/wcap)** *(Pure C)* — Minimalist Win32 reference for `Windows.Graphics.Capture` window isolation.

### Local Transcription & Study-Notes UX References
*   **[nerdsmt/lecture-scribe](https://github.com/nerdsmt/lecture-scribe)** *(Python)* — Blueprint for educational lecture workflows, per-course jargon lists, and local LLM study-guide prompts.
*   **[Zackriya-Solutions/meetily](https://github.com/Zackriya-Solutions/meetily)** & **[ZapYap-com/note67](https://github.com/ZapYap-com/note67)** *(Rust / TypeScript)* — Reference architectures for local Whisper + VAD + local LLM summarization pipelines on Windows.

---

## 5. Core User Workflow
1.  **Select Source:** User selects either a specific webinar window (e.g., Chrome, Zoom, Teams) or a monitor.
2.  **Configure Session (Optional):** User enters a session title (e.g., `AWS_Networking_101`) and optional comma-separated jargon/keywords (e.g., `VPC, CIDR, Transit Gateway`) to guide Whisper accuracy.
3.  **Record & Capture Slides:**
    *   User clicks **Start Recording**. App enables sleep prevention and records video (WGC) + system audio (WASAPI Loopback; mic disabled by default) using crash-safe output.
    *   Whenever an important slide, diagram, or code snippet appears, the user presses **`Ctrl + Click`** (or global hotkey **`F9`**) to snap a timestamped screenshot of the captured source without interrupting the recording.
    *   If the webinar takes a break, the user can **Pause/Resume**; the recording stopwatch excludes paused time so all screenshot timestamps stay synchronized with the video timeline.
4.  **Stop & Auto-Process:** User clicks **Stop Recording**. The app releases sleep prevention, finalizes/remuxes `recording.mp4`, and runs the sequential post-processing pipeline with a live progress log:
    *   **Step A (Audio Extract):** `ffmpeg` extracts 16 kHz mono WAV (`audio.wav`).
    *   **Step B (Transcribe — MVP Mandatory):** `whisper-cli.exe` transcribes `audio.wav` using Vulkan GPU acceleration + VAD + jargon prompt, outputting `transcript.txt` and `transcript.srt`.
    *   **Step C (Study Notes & Slide Embedding — Toggleable):** App runs chunked map-reduce summarization via the local LLM API and automatically embeds captured screenshots (`slides/slide_HH-MM-SS.png`) at their corresponding timestamps in `notes.md`.
    *   **Step D (Cleanup):** Optionally deletes intermediate `audio.wav` once transcription succeeds.
5.  **Output Structure:**
    ```text
    ~/Videos/WebinarScribe/2026-12-04_1830_AWS_Networking_101/
    ├── recording.mp4
    ├── bookmarks.json         # Timestamped screenshot metadata
    ├── transcript.txt
    ├── transcript.srt
    ├── notes.md               # Structured study notes with embedded slide images
    └── slides/
        ├── slide_00-08-14.png
        ├── slide_00-22-45.png
        └── slide_01-15-03.png
    ```

---

## 6. Functional Requirements

### 6.1 Capture Engine & Long-Session Reliability (Phase 1 — MVP)
*   **FR-1.1 Window & Display Selection:** Enumerate active monitors and recordable application windows; allow user to pick one before recording.
*   **FR-1.2 System Audio Loopback:** Capture Windows system audio via WASAPI Loopback by default. Include a toggle for Microphone input (default: **OFF**).
*   **FR-1.3 Crash-Safe Recording (2+ Hour Resilience):** Configure `ScreenRecorderLib` for fragmented MP4 (`fMP4` / `IsFragmentedMp4Enabled = true`) or record to `.mkv` and fast-remux (`ffmpeg -i input.mkv -c copy recording.mp4`) on Stop so a power loss or crash at 1:55 never corrupts the entire recording.
*   **FR-1.4 Hardware-Accelerated Encoding:** Encode H.264 video (1080p or native window resolution, configurable 15 or 30 fps — 15 fps recommended default for slide-heavy webinars to cut file size) + AAC audio.
*   **FR-1.5 Windows Sleep & Display Lock Prevention:** Call Win32 `SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)` when recording starts, and restore `SetThreadExecutionState(ES_CONTINUOUS)` on Stop or app exit.
*   **FR-1.6 Recording Controls & Accurate Timeline:** Start, Pause/Resume, Stop buttons, live elapsed recording timer (`HH:MM:SS`, excluding paused intervals), and live file size indicator.

### 6.2 Timestamped Screenshot Capture (Phase 1 — MVP)
*   **FR-2.1 Modifier-Click & Hotkey Triggers:** While recording is active (and not paused), allow capturing a snapshot of the recorded window/display via:
    *   **Modifier + Left Click** (default: `Ctrl + Click`, configurable to `Alt + Click` or disabled) via a lightweight Win32 `WH_MOUSE_LL` hook.
    *   **Global Hotkey** (default: `F9`, configurable) via Win32 `RegisterHotKey`.
    *   **In-App "Snap Slide" Button** for manual capture.
*   **FR-2.2 Timeline-Synchronized Naming:** Name each PNG using the recording's active elapsed time (`slides/slide_HH-MM-SS.png`) and append an entry to `bookmarks.json`:
    ```json
    [
      {
        "timestampSeconds": 872,
        "timestampFormatted": "00:14:32",
        "fileName": "slides/slide_00-14-32.png",
        "note": ""
      }
    ]
    ```
*   **FR-2.3 Non-Intrusive Feedback:** Show a brief visual indicator in the app status bar (and optional subtle sound/flash) confirming the screenshot was saved, without stealing focus from the webinar window.

### 6.3 Local Transcription Pipeline (Phase 1 — MVP)
*   **FR-3.1 FFmpeg Audio Extraction:** Automatically convert `recording.mp4` to 16 kHz, 16-bit mono PCM WAV:
    ```bash
    ffmpeg -y -i recording.mp4 -ar 16000 -ac 1 -c:a pcm_s16le audio.wav
    ```
*   **FR-3.2 Whisper.cpp Vulkan Execution with VAD & Jargon Prompt:** Invoke `whisper-cli.exe` with configurable paths, Voice Activity Detection (to skip silent breaks and prevent hallucination loops), and `--prompt` for course-specific terminology:
    ```bash
    whisper-cli.exe -m "<model_path>" -f "audio.wav" -otxt -osrt --vad --vad-model "<vad_model_path>" --prompt "<jargon_keywords>"
    ```
    *(If VAD model path is not configured, fall back cleanly without `--vad` and log a note.)*
*   **FR-3.3 Live Process Logging:** Stream `stdout`/`stderr` from `ffmpeg` and `whisper-cli.exe` into a collapsible log panel in the UI so the user can confirm Vulkan GPU usage (`ggml_vulkan`) and progress.
*   **FR-3.4 Auto-Cleanup Option:** Configurable toggle (default: **ON**) to delete `audio.wav` after `.txt` and `.srt` are successfully written.
*   **FR-3.5 Re-process Existing Videos:** Allow browsing or dragging/dropping an existing `.mp4` (and optional `bookmarks.json`) to run transcription + notes without recording.

### 6.4 Chunked Local LLM Study Notes & Slide Embedding (Phase 2)
*   **FR-4.1 OpenAI-Compatible Client:** Send requests to a configurable local endpoint (e.g., `http://localhost:8080/v1/chat/completions`) with configurable model name, temperature (`0.2`), and context budget (default: `8192` tokens to stay comfortably inside 8 GB VRAM).
*   **FR-4.2 Two-Pass Map-Reduce Chunking (2+ Hour Support):**
    *   Parse `transcript.srt` into timestamped blocks.
    *   If total estimated tokens exceed the single-pass budget (~6,000 tokens), split into ~25–30 minute chronological chunks (~5,000–6,000 tokens each) with a small overlap (~200 tokens).
    *   **Map Pass:** Summarize each chunk into structured notes preserving `[HH:MM:SS]` timestamp anchors and any `[SLIDE: slides/slide_HH-MM-SS.png]` markers that fall within that chunk's time range.
    *   **Reduce Pass:** Synthesize all chunk summaries into one cohesive `notes.md` study guide.
*   **FR-4.3 Auto-Embedding Captured Slides:**
    *   Before sending transcript chunks to the LLM, inject each `bookmarks.json` entry inline at the nearest `.srt` timestamp as a marker (e.g., `[CAPTURED SLIDE at 00:14:32 -> ![Slide 00:14:32](slides/slide_00-14-32.png)]`).
    *   Instruct the LLM to preserve these Markdown image links in the relevant sections of `notes.md`.
    *   Also include a deterministic **Appendix: All Captured Slides** section at the bottom of `notes.md` (with timestamps and surrounding transcript snippets) so no screenshot is ever lost even if the LLM omits one.
*   **FR-4.4 Educational Study Prompt:** Default system prompt tailored for training webinars:
    *   Executive Summary (3–5 bullets)
    *   Key Concepts & Definitions
    *   Step-by-Step Procedures / Demos Covered (with timestamps & embedded slides)
    *   Important Commands, Formulas, or Technical Terms
    *   Q&A / Common Pitfalls Mentioned
*   **FR-4.5 Graceful Degradation:** If the local LLM server is offline or unreachable, log a clear warning and **keep the video, slides, and transcript intact**.

### 6.5 Optional Post-MVP Enhancements (Phase 3)
*   **FR-5.1 Slide OCR:** Run built-in Windows OCR (`Windows.Media.Ocr`) on each PNG in `slides/` and include extracted slide text alongside the `[CAPTURED SLIDE]` marker so the LLM captures code/URLs shown on screen but not spoken aloud.
*   **FR-5.2 Automated Scene-Change Extraction:** Optional fallback using `ffmpeg` scene filter (`select='gt(scene,0.3)'`) for sessions where the user didn't manually snap slides.
*   **FR-5.3 Per-App Audio Isolation:** Upgrade audio capture to WASAPI Process Loopback (Windows 10 2004+ / 11) to record only the webinar app/browser and ignore system notification pings.

### 6.6 Settings & Configuration
*   Configurable paths & options:
    *   Output base directory
    *   Video FPS (15 / 30) & Crash-safe mode toggle
    *   Screenshot trigger (`Ctrl + Click`, `Alt + Click`, Global Hotkey `F9`)
    *   `ffmpeg.exe` (default: check system `PATH`)
    *   `whisper-cli.exe` (default: `C:\whisper\whisper.cpp\build\bin\Release\whisper-cli.exe`)
    *   Whisper model `.bin` file (default: `C:\whisper\whisper.cpp\models\ggml-large-v3-turbo.bin`)
    *   Optional Whisper VAD model `.bin` file
    *   Local LLM Base URL, Model Name, Max Chunk Tokens, and Enable/Disable toggle
    *   Auto-delete intermediate `.wav` toggle
*   **"Test Setup" Button:** Verifies `ffmpeg`, `whisper-cli.exe`, model file existence, and pings the local LLM endpoint.

---

## 7. Non-Functional Requirements
*   **100% Local & Private:** Zero external cloud API calls or telemetry.
*   **Crash & Exit Safety:** Always release `SetThreadExecutionState`, unhook Win32 mouse/hotkey hooks, finalize/remux video, and terminate child `ffmpeg`/`whisper-cli` processes cleanly on exit.
*   **Non-Blocking UI:** All capture callbacks, hooks, external processes, and HTTP calls must run asynchronously (`async`/`await`) with `CancellationToken` support so the WPF UI never freezes.

---

## 8. Proposed Repository Structure
```text
WebinarScribe/
├── .gitignore
├── README.md
├── PRD.md
├── WebinarScribe.sln
└── src/
    └── WebinarScribe/
        ├── WebinarScribe.csproj
        ├── App.xaml / App.xaml.cs
        ├── Models/
        │   ├── AppSettings.cs
        │   ├── CaptureSource.cs
        │   ├── SlideBookmark.cs
        │   └── SessionResult.cs
        ├── Native/
        │   ├── PowerManagement.cs          # SetThreadExecutionState P/Invoke
        │   └── GlobalInputHook.cs          # WH_MOUSE_LL (Ctrl+Click) & RegisterHotKey
        ├── Services/
        │   ├── IRecordingService.cs
        │   ├── ScreenRecorderService.cs    # ScreenRecorderLib + live snapshot + fMP4
        │   ├── FfmpegService.cs            # Remux, WAV extraction & optional scene capture
        │   ├── WhisperService.cs           # whisper-cli.exe Vulkan + VAD + prompt runner
        │   ├── SrtParser.cs                # Parses .srt & aligns SlideBookmarks
        │   ├── LlmNotesService.cs          # Chunked map-reduce OpenAI-compatible client
        │   ├── PipelineOrchestrator.cs     # Sequential job runner
        │   └── SettingsService.cs          # JSON persistence
        ├── ViewModels/
        │   ├── MainViewModel.cs
        │   └── SettingsViewModel.cs
        └── Views/
            ├── MainWindow.xaml
            └── SettingsWindow.xaml
```

---

## 9. Phased Implementation Plan (For Claude Code)

### Milestone 1: Project Scaffold & Git Setup
*   Initialize `.NET 8` WPF project (`WebinarScribe.sln`), add `ScreenRecorderLib` and `CommunityToolkit.Mvvm` NuGet packages.
*   Create `.gitignore` (standard Visual Studio / .NET + ignore `*.mp4`, `*.mkv`, `*.wav`, `*.bin`).
*   Verify `dotnet build` succeeds cleanly.

### Milestone 2: Core Recording, Sleep Prevention & Crash-Safe Output (MVP)
*   Implement `PowerManagement.cs` (`SetThreadExecutionState`).
*   Implement `ScreenRecorderService` to enumerate windows/monitors, record video + WASAPI system audio in crash-safe mode (`fMP4`), and track active elapsed time across Pause/Resume.
*   Build `MainWindow.xaml` with source dropdown, session title, jargon input, Start/Pause/Stop buttons, timer, and status log.

### Milestone 3: Timestamped Screenshot Capture (MVP)
*   Implement `GlobalInputHook.cs` (`Ctrl + Click` and `F9` hotkey) with clean disposal.
*   Wire snapshot capture in `ScreenRecorderService` to save `slides/slide_HH-MM-SS.png` and append to `bookmarks.json`.
*   Add live screenshot counter and "Snap Slide" button to `MainWindow.xaml`.

### Milestone 4: Local Transcription Pipeline (MVP)
*   Implement `SettingsService` + `SettingsWindow.xaml` with path pickers and "Test Setup" validation.
*   Implement `FfmpegService` (MP4 → 16 kHz mono WAV) and `WhisperService` (`whisper-cli.exe` with live stdout/stderr streaming, `--prompt`, and optional `--vad`).
*   Wire `PipelineOrchestrator` to run automatically after Stop (with optional `.wav` cleanup) and support "Transcribe Existing MP4".

### Milestone 5: Chunked Local LLM Study Notes & Slide Embedding
*   Implement `SrtParser.cs` to align `bookmarks.json` timestamps into `.srt` text blocks.
*   Implement `LlmNotesService.cs` with two-pass map-reduce chunking for 2+ hour webinars, embedded Markdown image links, and the deterministic slide appendix.
*   Add UI toggle ("Generate Study Notes after transcription") and "Open Output Folder" button.

### Milestone 6: Post-MVP Polish
*   Optional Windows OCR (`Windows.Media.Ocr`) on captured slides to enrich LLM context.
*   Optional FFmpeg scene-change slide extraction fallback.

---

## 10. Instructions for Claude Code
When working on this repository:
1.  **Build Milestone by Milestone:** Complete and verify `dotnet build` at the end of each milestone before moving to the next.
2.  **Keep Commits Atomic:** Make clean, descriptive git commits after each milestone (e.g., `feat: add Ctrl+Click and F9 timestamped screenshot capture`).
3.  **Respect MVVM & Async:** Keep UI code-behind minimal; use `CommunityToolkit.Mvvm` and `async`/`await` with `CancellationToken` support for all external processes (`ffmpeg`, `whisper-cli.exe`).
4.  **Clean Up Native Resources:** Always unhook `WH_MOUSE_LL`, unregister hotkeys, and reset `SetThreadExecutionState` in `Dispose()` / `OnExit()`.
5.  **Never Hardcode User Paths:** Always read binary/model paths from `SettingsService` with sensible defaults.