# Scribe

Scribe records a screen or one window on a Windows PC through OBS Studio, lets you snap slides with one keystroke, and then turns the recording into a transcript and an LLM-ready Markdown file with the slides placed at the right timestamps. Everything runs locally: audio is transcribed by whisper.cpp on the GPU (Vulkan), and nothing is sent to a cloud service. This README takes a fresh Windows 10/11 PC from zero to a first recording. The target machine is a Ryzen 7 5800 with a Radeon RX 6600 XT 8 GB, which means Vulkan only (no CUDA, no ROCm).

## Architecture

![Architecture](docs/architecture.png)

Scribe drives OBS on one Windows PC, saves a recording and slide screenshots into a session folder, and transcribes it with whisper.cpp on the GPU (Vulkan); nothing leaves the PC at run time. Re-render with `node docs/design/architecture/render.mjs docs/design/architecture/architecture.layout.mjs --out docs --name architecture`; add `--check` to verify that the SVG matches the layout.

## What you get

Each recording becomes one session folder under `%USERPROFILE%\Videos\WebinarScribe\`:

```
2026-12-04_1830_AWS_Networking_101\
├── session.json        stage status, pause intervals, clock anchor
├── recording.mp4       the video (OBS .mkv remuxed, no re-encode)
├── bookmarks.jsonl     one JSON line per slide snap
├── slides\*.png        full-resolution slide captures, named by timestamp
├── transcript.srt / transcript.txt / transcript.json
└── transcript.md       LLM-ready transcript with slides embedded
```

Paste `transcript.md` into any LLM to get notes. The app itself makes no LLM calls.

## Windows setup

Do the steps in order. Each has a check; do not move on until the check passes. Use **Windows PowerShell or Windows Terminal** unless a step says otherwise. After any step that changes PATH, open a **new** terminal before the check.

`winget` ships with current Windows 10/11 (App Installer). Confirm with `winget --version`. Package IDs below were confirmed to exist in the [winget-pkgs repository](https://github.com/microsoft/winget-pkgs/tree/master/manifests) on 2026-12-04; run `winget show <id>` if one is ever rejected. If every install fails with `0x8a15005e` (seen on a network that intercepts TLS: winget fails while searching the Microsoft Store source), add `--source winget` to each `winget install` command.

### 1. Update the AMD graphics driver (Vulkan)

Why: Vulkan support comes with the AMD Adrenalin driver (the Vulkan SDK does not install a GPU driver; see [LunarG Getting Started](https://vulkan.lunarg.com/doc/view/latest/windows/getting_started.html)).

1. Download the current Adrenalin driver for the RX 6600 XT from AMD's support site and install it. Reboot.
2. Check it after step 6 (the Vulkan SDK provides `vulkaninfo`).

### 2. Git

Why: to clone this repo and whisper.cpp.

```powershell
winget install --id Git.Git -e
```

Check (new terminal): `git --version`.

### 3. uv, then Python 3.12

Why: uv manages Python and the project's dependencies.

```powershell
winget install --id astral-sh.uv -e
```

Alternative, the official installer from astral.sh:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Source: [uv installation docs](https://docs.astral.sh/uv/getting-started/installation/). Then, in a new terminal:

```powershell
uv python install 3.12
uv --version
```

If uv fails with a certificate error (`UnknownIssuer`), the network is intercepting TLS. Tell uv to trust the Windows certificate store for this terminal, then retry (uv 0.11+; older uv used `UV_NATIVE_TLS`, now deprecated):

```powershell
$env:UV_SYSTEM_CERTS = "1"
```

### 4. FFmpeg (ffmpeg and ffprobe on PATH)

Why: extracts the audio for transcription and remuxes the recording to MP4.

```powershell
winget install --id Gyan.FFmpeg -e
```

Check (new terminal): `ffmpeg -version` and `ffprobe -version` both print a version.

### 5. OBS Studio

Why: records the screen and audio and takes the slide screenshots. You need OBS 30 or newer.

```powershell
winget install --id OBSProject.OBSStudio -e
```

Check: start OBS once from the Start menu and accept the auto-configuration wizard or cancel it; the main window opens. Configuration comes later (see "Configure").

### 6. Build toolchain for whisper.cpp

There are no official Windows Vulkan binaries of whisper.cpp (latest release is v1.9.6), so you build it yourself. That needs three installs.

**6a. Visual Studio 2022 Build Tools with the C++ workload.** `winget install` alone gives only the core workload, so pass the workload through `--override` (see [Microsoft: winget with Visual Studio](https://learn.microsoft.com/en-us/visualstudio/install/use-command-line-parameters-to-install-visual-studio?view=vs-2022)). The workload ID for "Desktop development with C++" in Build Tools is `Microsoft.VisualStudio.Workload.VCTools` ([workload IDs](https://learn.microsoft.com/en-us/visualstudio/install/workload-component-id-vs-build-tools?view=vs-2022)). This takes several minutes and needs an elevated prompt; winget will ask for approval.

```powershell
winget install --id Microsoft.VisualStudio.2022.BuildTools -e --override "--passive --wait --norestart --add Microsoft.VisualStudio.Workload.VCTools --add Microsoft.VisualStudio.Component.VC.Tools.x86.x64 --add Microsoft.VisualStudio.Component.Windows11SDK.22621"
```

This names the MSVC x64 compiler and a Windows SDK (component IDs from Microsoft's [Build Tools component list](https://learn.microsoft.com/en-us/visualstudio/install/workload-component-id-vs-build-tools?view=vs-2022)). Do not use `--includeRecommended`. That also installs the ARM64 desktop SDK packages. On 2026-12-04 the 10.0.26100 installer's "SDK ARM64 Redistributables" MSI failed (`0x80070643`) and rolled the whole kit back, while winget still reported success. The same 10.0.26100 kit is fine when installed with only the x64 and x86 desktop features.

**Check, and do not skip it:** winget can report success with the SDK missing, so check for the file the linker needs. This must print `True`:

```powershell
Test-Path "C:\Program Files (x86)\Windows Kits\10\Lib\*\um\x64\kernel32.lib"
```

If it prints `False`, the SDK rolled back. From an elevated PowerShell, reinstall the cached 10.0.26100 kit with only the desktop x64 and x86 features, then check again. This command exited 0 on 2026-12-04 and wrote `Lib\10.0.26100.0\um\x64\kernel32.lib`. SDK 22621 was not required.

```powershell
& "C:\ProgramData\Microsoft\VisualStudio\Packages\Win11SDK_10.0.26100,version=10.0.26100.18,productarch=neutral\winsdksetup.exe" /features OptionId.DesktopCPPx64 OptionId.DesktopCPPx86 /quiet /norestart
```

**6b. CMake.**

```powershell
winget install --id Kitware.CMake -e
```

Check (new terminal): `cmake --version`.

**6c. Vulkan SDK (LunarG).** whisper.cpp needs the SDK headers and the `glslc` shader compiler to build the Vulkan backend. The installer sets `VULKAN_SDK` and puts its `Bin` folder at the front of the system PATH ([LunarG docs](https://vulkan.lunarg.com/doc/view/latest/windows/getting_started.html)).

```powershell
winget install --id KhronosGroup.VulkanSDK -e
```

Open a **new** terminal (programs open during the install do not see the new PATH). Checks:

```powershell
echo $env:VULKAN_SDK
glslc --version
vulkaninfo --summary
```

`vulkaninfo --summary` prints a short list of the instance and the GPUs ([Vulkan-Tools docs](https://fuchsia.googlesource.com/third_party/Vulkan-Tools/+/HEAD/vulkaninfo/vulkaninfo.md)). Under "Devices" you should see an entry containing `AMD Radeon RX 6600 XT`. If the GPU is missing, reinstall the Adrenalin driver (step 1) and reboot. Seeing only "llvmpipe" or Microsoft "Dozen"/"WARP" means no real GPU driver is exposing Vulkan (unverified naming).

### 7. Get the project

The repo is public, so cloning needs no sign-in. Sign-in is needed only to push changes: Git for Windows includes Git Credential Manager, which opens a browser sign-in on the first push (unverified; check `git credential-manager --version`). The alternative is the GitHub CLI: `winget install --id GitHub.cli -e` (unverified ID), then `gh auth login` (interactive; choose HTTPS) and `gh auth setup-git` (unverified what it configures). Before your first commit, set your identity to your GitHub noreply address (GitHub → Settings → Emails) so your personal email never lands in public history: `git config user.email "<id>+<user>@users.noreply.github.com"`.

```powershell
cd $env:USERPROFILE
git clone https://github.com/mkcd36/screen-scribe
cd screen-scribe
uv sync
```

Check: `uv run scribe version` prints `screen-scribe 0.1.0`.

### 8. Build whisper.cpp with Vulkan

Why: transcription runs on the RX 6600 XT instead of the CPU.

Use **Developer PowerShell for VS 2022** (Start menu) for the build, or any terminal opened after steps 6a to 6c. The whisper.cpp README gives these two commands for the Vulkan build ([whisper.cpp README](https://github.com/ggml-org/whisper.cpp#vulkan-gpu-support)); the README has no dedicated Windows section, so the shell choice is a safe default rather than a documented requirement.

```powershell
cd $env:USERPROFILE
git clone --branch v1.9.6 --depth 1 https://github.com/ggml-org/whisper.cpp
cd whisper.cpp
cmake -B build -DGGML_VULKAN=1
cmake --build build -j --config Release
```

`--branch v1.9.6` pins the release this app was checked against (the same version Homebrew installs on the Mac), so both machines transcribe identically. CMake 4.x warns that whisper.cpp's `cmake_minimum_required` is below 3.10; that warning is harmless. If configure fails for any reason, delete the `build` folder before retrying (`Remove-Item -Recurse -Force build`), because CMake caches the failed result.

The Visual Studio generator is multi-config, so the executable lands in a `Release` folder. This path is the one the repo's own `download-vad-model.cmd` falls back to:

```
%USERPROFILE%\whisper.cpp\build\bin\Release\whisper-cli.exe
```

Check:

```powershell
.\build\bin\Release\whisper-cli.exe --help
```

### 9. Download the whisper model and the VAD model

Both scripts download from Hugging Face with PowerShell's BITS transfer. **Pass `models` as the second argument.** Without it the files land in whatever folder you ran the command from, not in `models\` (the scripts read `%CD%` inside a parenthesized block, so it resolves to the caller's folder). Run these from the `whisper.cpp` folder:

```powershell
.\models\download-ggml-model.cmd large-v3-turbo models
.\models\download-vad-model.cmd silero-v6.2.0 models
dir models\*.bin
```

Measured sizes: `ggml-large-v3-turbo.bin` is 1,624,555,275 bytes (about 1.5 GB) and `ggml-silero-v6.2.0.bin` is 885,098 bytes.

Expected files: `ggml-large-v3-turbo.bin` and `ggml-silero-v6.2.0.bin`. Sources: the [model script](https://github.com/ggml-org/whisper.cpp/blob/master/models/download-ggml-model.cmd) and the [VAD script](https://github.com/ggml-org/whisper.cpp/blob/master/models/download-vad-model.cmd). (The whisper.cpp README's VAD example names the file `silero-v6.2.0-ggml.bin`, but the script saves `ggml-silero-v6.2.0.bin`. Trust the script.)

### 10. Prove whisper is using the GPU

```powershell
.\build\bin\Release\whisper-cli.exe -m models\ggml-large-v3-turbo.bin -f samples\jfk.wav
```

`samples\jfk.wav` ships in the whisper.cpp repo. Near the top of the output you want `ggml_vulkan: Found 1 Vulkan devices:` followed by a line naming the Radeon RX 6600 XT. Confirmed on v1.9.6 (`96ec4d9`) on 2026-12-04: that line named `AMD Radeon RX 6600 XT (AMD proprietary driver)`, `use gpu = 1`, and the 11-second clip transcribed in 7.2 s. If no `ggml_vulkan` line appears, whisper ran on the CPU; see Troubleshooting.

## Configure

### Settings file

Create `%APPDATA%\WebinarScribe\settings.json` (that is `C:\Users\<you>\AppData\Roaming\WebinarScribe\settings.json`). Forward slashes avoid JSON escaping; double backslashes also work. Replace `<you>` with your Windows user name.

```powershell
New-Item -ItemType Directory -Force "$env:APPDATA\WebinarScribe" | Out-Null
notepad "$env:APPDATA\WebinarScribe\settings.json"
```

```json
{
  "whisper_cli": "C:/Users/<you>/whisper.cpp/build/bin/Release/whisper-cli.exe",
  "whisper_model": "C:/Users/<you>/whisper.cpp/models/ggml-large-v3-turbo.bin",
  "vad_model": "C:/Users/<you>/whisper.cpp/models/ggml-silero-v6.2.0.bin",
  "output_base": "D:/WebinarScribe"
}
```

`output_base` is optional; leave it out to use `%USERPROFILE%\Videos\WebinarScribe`. Every setting can also be set by an environment variable named `SCRIBE_<NAME>` (for example `SCRIBE_WHISPER_MODEL`), which wins over the file; `SCRIBE_SETTINGS` points to a different settings file.

| Setting | Default | Meaning |
|---|---|---|
| `ffmpeg`, `ffprobe` | `ffmpeg`, `ffprobe` | binaries found on PATH, or full paths |
| `whisper_cli` | `whisper-cli` | path to `whisper-cli.exe` |
| `whisper_model` | (none) | `ggml-large-v3-turbo.bin`; required to transcribe |
| `vad_model` | (none) | `ggml-silero-v6.2.0.bin`; strongly recommended |
| `language` | `en` | spoken language |
| `keep_wav` | `false` | keep `audio.wav` after transcription |
| `output_base` | `~/Videos/WebinarScribe` | where session folders go |
| `obs_host`, `obs_port` | `localhost`, `4455` | OBS WebSocket address |
| `obs_source` | (current scene) | source or scene to screenshot for slide snaps |
| `snap_hotkey` | `ctrl+alt+s` | global hotkey that snaps a slide. Two modifiers with no letter also work, for example `ctrl+shift` |
| `remux_to_mp4` | `true` | remux OBS's `.mkv` to `recording.mp4` after Stop |

Check everything so far:

```powershell
cd $env:USERPROFILE\screen-scribe
uv run scribe doctor
```

Expect `ok` on ffmpeg, ffprobe, whisper-cli and the whisper model, and `ok` (or `warn`) on the VAD model.

### OBS setup

1. **Turn on the WebSocket server.** In OBS: Tools, then WebSocket Server Settings (older guides call it "obs-websocket Settings"; see the [OBS remote control guide](https://obsproject.com/kb/remote-control-guide)). Tick Enable WebSocket server, keep Enable Authentication on, and use Show Connect Info or set your own password and copy it. The default port is 4455, which matches the app's default (unverified in the KB; the app's `obs_port` default is 4455). The app needs obs-websocket 5.3 or newer, which means OBS 30+.
2. **Create a scene** (for example "Webinar") with a **Window Capture** source pointing at the browser or Teams window that shows the slides. Do not minimize that window while recording.
   - If the capture is black, see Troubleshooting.
3. **Audio.**
   - Easiest: leave the default Desktop Audio on and mute the microphone in the OBS mixer.
   - Webinar audio only: add an **Application Audio Capture (BETA)** source for the webinar app and, to avoid echo, set Desktop Audio to Disabled in Settings, then Audio. It needs OBS 28+ and Windows 10 version 2004 or later; for Chrome or other apps whose window title changes, use the match-by-executable option ([OBS guide](https://obsproject.com/kb/application-audio-capture-guide)). OBS 30.1+ also offers a "Capture Audio (BETA)" tick box on the Window Capture source itself.
4. **Recording output** (Settings, then Output, Output Mode: Advanced, Recording tab):
   - **Recording Format: MKV.** It survives a crash, and the app remuxes it to MP4 on Stop with no re-encode. Hybrid MP4 (OBS 30.2+, beta, crash-recoverable; [release notes](https://github.com/obsproject/obs-studio/releases/tag/30.2.0)) also works because the app skips the remux for `.mp4` files, but MKV is the safe default.
   - **Video Encoder: AMD HW H.264 (AMF).** This is the RX 6600 XT's hardware encoder (the encoder name was not checked against an OBS source; unverified).
   - **Pause needs a recording encoder of its own.** If OBS is in Simple mode with Recording Quality "Same as stream", OBS cannot pause; it silently ignores the request and `scribe record` reports "OBS did not pause" (seen on OBS 33). In Advanced mode, avoid "(Use stream encoder)" for the same reason (inferred, unverified).
   - **Rate control CBR, bitrate about 3000 to 4000 Kbps.** Slide content compresses well; this is a suggestion, not a measured figure (unverified).
   - Let the app control the folder: it sets OBS's recording directory to the session folder at the start of each recording.
5. **Store the OBS password** (next section).

### Store the OBS password

The password is never kept in `settings.json`. The app reads it from the environment variable `SCRIBE_OBS_PASSWORD`, or else from the Windows credential store through the `keyring` package, service `webinar-scribe-obs`, account = your Windows user name. `keyring` is installed with the project by `uv sync`.

**Recommended: the credential store.**

```powershell
uv run python -m keyring set webinar-scribe-obs $env:USERNAME
```

It prompts for the password (paste the one from OBS). The syntax `keyring set SERVICE USER` and the `python -m keyring` form come from the [keyring docs](https://pypi.org/project/keyring/). `scribe record` then finds it on its own. (The Windows Credential Manager backend was not tested on Windows; unverified.)

**Alternative: a user environment variable.** Simpler, but the password sits in plain text in the registry under `HKCU\Environment`. It applies only to terminals opened after you run it.

```powershell
setx SCRIBE_OBS_PASSWORD "paste-password-here"
```

## Daily use

Open OBS and leave it open. Then start the Scribe page:

```powershell
uv run python scripts/scribe_page.py
```

The page chooses the OBS source. **Whole screen** records that monitor, including whatever you drag onto it. **One window** records that app with Modern (WGC), so other windows can cover it and stay out of the video. Leave the chosen window open. Do not press Record inside OBS. Start on the page. **Ctrl+Shift** snaps a slide when `snap_hotkey` is `ctrl+shift` (the Screenshot button does the same). Stop writes `recording.mp4`, `slides\`, and `transcript.md` in a new folder under `output_base`.

The terminal does the same job:

```powershell
cd $env:USERPROFILE\screen-scribe
uv run scribe record --title "AWS Networking 101" --prompt "VPC, CIDR, Transit Gateway"
```

`--prompt` is optional: a short list of jargon that helps whisper spell terms correctly.

`scribe record` connects to OBS, creates `YYYY-MM-DD_HHMM_<title>` under the output folder, and starts recording. While it runs:

| Key | Action |
|---|---|
| `snap_hotkey` (default **Ctrl+Alt+S**; **Ctrl+Shift** is `ctrl+shift`) or **Enter** | snap the current slide |
| `p` | pause or resume |
| `q` | stop |

On stop, the app remuxes to `recording.mp4` and runs processing (audio, transcribe, render) automatically. Do not run anything else GPU-heavy while it processes. The result is `transcript.md` in the session folder.

If the PC or the app crashed mid-session, finalize what was left behind:

```powershell
uv run scribe recover
```

## Re-processing an existing video

```powershell
uv run scribe process "<session-folder>"
uv run scribe process "C:\path\to\video.mp4"
uv run scribe process "<session-folder>" --from transcribe
uv run scribe process "<session-folder>" --force
```

`--from` restarts at a stage (`audio`, `transcribe` or `render`); `--force` re-runs every stage. Stages whose output is already up to date are skipped.

## Troubleshooting

| Symptom | Meaning and fix |
|---|---|
| `scribe doctor` shows `MISSING ffmpeg` or `ffprobe` | Not on PATH. Reopen the terminal after step 4, or set `ffmpeg`/`ffprobe` to full paths in `settings.json`. |
| `MISSING whisper-cli` | `whisper_cli` is not set or the path is wrong. Use forward slashes and the full path to `...\build\bin\Release\whisper-cli.exe`. |
| `MISSING whisper model` | `whisper_model` is empty or the file does not exist. Check with `dir` and re-run step 9. |
| `warn VAD model` | Not fatal: transcription still runs but without voice-activity filtering. Set `vad_model` to `ggml-silero-v6.2.0.bin` (long silences can cause repeated or invented text without it). |
| `settings file:` line shows an unexpected path | `SCRIBE_SETTINGS` is set in your environment; clear it or point it at the right file. |
| `scribe record` cannot reach OBS | OBS must be running with the WebSocket server enabled. Check port 4455 against `obs_port`, and that the password matches (an authentication error usually means the stored password is stale; re-run the `keyring set` command). |
| Window capture is black | On OBS 33 the working method is **Modern (WGC)**. Automatic and Legacy (BitBlt) miss hardware-accelerated windows and record a black picture while desktop audio still works. The Scribe page sets Modern (WGC) when you pick One window. If a browser is still black, turn off that browser's hardware acceleration and restart it ([forum report](https://obsproject.com/forum/threads/window-capture-shows-black-only-for-chrome.135388)). Whole screen (Display Capture) records the monitor instead, including other windows on top. |
| Whisper falls back to CPU (no `ggml_vulkan` line, very slow) | It was built without Vulkan. Delete the `build` folder in `whisper.cpp`, confirm `glslc --version` and `echo $env:VULKAN_SDK` work in the same terminal, and re-run step 8. Confirm the GPU is listed by `vulkaninfo --summary` and update the Adrenalin driver. |
| `cmake` cannot find Vulkan or `glslc` | The terminal was opened before the Vulkan SDK install. Open a new Developer PowerShell and retry. |
| `LNK1181: cannot open input file 'kernel32.lib'` during configure | The Windows SDK rolled back after the ARM64 redistributable failed, even though Build Tools "installed". Run the step 6a `winsdksetup.exe` repair (x64 and x86 desktop features only), delete whisper.cpp's `build` folder, and configure again. CMake's `cmTC_*.exe` files are that compiler test, not state. |
| `winget` fails every package with `0x8a15005e` | The Microsoft Store source is failing (seen behind TLS-intercepting networks). Add `--source winget` to the install command. |
| `uv sync` or `uv python install` fails with `UnknownIssuer` | The network is intercepting TLS. Run `$env:UV_SYSTEM_CERTS = "1"` in that terminal and retry. |
| `dir models\*.bin` finds nothing after step 9 | The models were saved in the folder you ran the script from. Move them into `models\`, or re-run with `models` as the second argument. |
| Ctrl+Alt+S does nothing, or the app says the hotkey is taken | Another program owns that global combination. Set a different `snap_hotkey` in `settings.json` (for example `ctrl+shift` or `ctrl+alt+g`), or use Enter in the terminal. |
| Slide snap fails | `obs_source` names a source that does not exist. Leave it empty to use the current scene, or set it to the exact source name. |

## Developing on macOS

The processing pipeline runs on macOS with whisper.cpp's Metal backend. The recorder and global hotkey are Windows-only.

```bash
brew install ffmpeg whisper-cpp
uv sync
uv run pytest
```

## Layout

```
screen-scribe/
├── docs/        Design review, original PRD, session log
├── scripts/     Python package (the scribe CLI, pipeline, recorder, Scribe page)
├── tests/       Pytest tests + synthetic fixtures
├── outputs/     Dated generated deliverables
├── archive/     Superseded material
└── assets/      Inputs and media
```

Design decisions: [`docs/DESIGN-REVIEW.md`](docs/DESIGN-REVIEW.md).

## License

MIT
