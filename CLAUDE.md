---
mode: LEAN
audience: SELF
classification:
  work_or_personal: PERSONAL
  personal_stakes: "NO"
  classified_at: 2026-12-04
---

# WebinarScribe

Records long-form training webinars on Windows and turns them, 100% locally, into a transcript, timestamped slide captures, and Markdown study notes (whisper.cpp + a local LLM).

| | |
|---|---|
| Repo | https://github.com/mkcd36/webinar-scribe (private, personal account `mkcd36`) |
| Design | [`docs/DESIGN-REVIEW.md`](docs/DESIGN-REVIEW.md), the adapted design. [`docs/PRD-original.md`](docs/PRD-original.md) is the input PRD, kept for reference only. |
| Target PC | Windows 10/11, Ryzen 7 5800, RX 6600 XT 8 GB, **Vulkan only** |
| Dev machine | macOS; the processing pipeline runs here with whisper.cpp Metal + Homebrew llama-server |

## Tech Stack

- **Language:** Python 3.12, uv, hatchling (portfolio standard)
- **Dependencies:** typer (the `scribe` CLI), httpx (the OpenAI-compatible client to llama-server)
- **External binaries (not pip):** `ffmpeg`, `whisper-cli` (whisper.cpp; on Windows, built with `-DGGML_VULKAN=1`), `llama-server` (llama.cpp)
- **Recorder:** **open decision.** OBS + `obsws-python` is recommended; a thin C# ScreenRecorderLib app is the fallback. See DESIGN-REVIEW.
- **Tests:** pytest (`uv run pytest -q`), plus ruff and pyright

## Architectural Invariants

- **100% local.** No cloud API calls or telemetry at runtime. The LLM is a local llama-server only.
- **The session folder is the contract.** The recorder writes it and `scribe process` reads it: `session.json`, `recording.mp4`, `bookmarks.jsonl`, `slides/`. The recorder is swappable behind it; change the schema only deliberately.
- **GPU stages run one at a time.** whisper exits before llama-server starts, and the pipeline owns the server's lifecycle. Nothing processes while a recording is live.
- **Code places slides, not the LLM.** Slide images and the appendix are inserted by code; the LLM never rewrites image paths.
- **Stages are idempotent and resumable.** Each stage skips when its output is newer than its input, and all writes are atomic.

## Conventions

- **TDD by default.** Write a failing test first for any behavior change. Fixtures are synthetic (short generated clips, fake SRT).
- **Never hardcode binary or model paths.** Read them from settings with sensible defaults.
- **Commit messages:** imperative mood, scoped (`<module>: <change>`).
- **Never commit** `.env`, recordings (`*.mp4`/`*.mkv`/`*.wav`), or model files (`*.bin`/`*.gguf`).
- **Prior art to port:** youtube-notes `scripts/drive_transcript.py` (ffmpeg audio extract, whisper segment parsing) and `scripts/frames.py` (`embed_frames_in_markdown`).
- **Artifacts:** `docs/` canonical, `outputs/` dated, `archive/` superseded, `assets/`, `scripts/`. `docs/ARTIFACTS.md` regenerates at every wrap.

## Security Rules

- **No hardcoded secrets.** None are needed today (everything is local).
- **Secrets:** API keys live in 1Password personal `Programs` vault. Read Keychain coordinates from `~/My Projects/_program/secrets/secrets.yml`; full spec at `~/My Projects/_program/secrets/SPEC.md`; cheat sheet at `~/My Projects/_program/references/secrets.md`. Add new secrets via `~/My Projects/_program/scripts/secrets-register.py`. Never add credential VALUES to `.env`.

## Session Continuity

Trigger `"wrap up"` or `"log this session"` at session end. That appends a **Lean Wrap** to `docs/SESSION-LOG.md` (Shipped / Ideas / Decisions / Next).

## Mode promotion

Run `mode-router` to re-evaluate. Promote to ENTERPRISE if others come to depend on it or it gets distributed.
