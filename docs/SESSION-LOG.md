# Session Log

## 2026-12-04: scaffold + design review

**Shipped:**
- LEAN Python scaffold (uv, ruff, pyright, pytest, typer `scribe` CLI stub)
- `docs/DESIGN-REVIEW.md`: parallel architecture, feasibility, and fact-check review of the original PRD (`docs/PRD-original.md`)

**Decisions:**
- Python processing pipeline over a C#/WPF single app (portfolio consistency, Mac-testable; .NET 8 is out of support)
- Session folder is the contract between the recorder and the pipeline

**Next:**
- Choose the recorder: OBS + obs-websocket (recommended) vs a thin C# ScreenRecorderLib app
- Run the three Windows spikes (OBS clock, whisper Vulkan on gfx1032, llama-server Vulkan)
- Milestone 1: pin the session-folder schema + fixtures
