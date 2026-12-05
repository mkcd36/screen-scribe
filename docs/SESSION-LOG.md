# Session Log

## 2026-12-04: scaffold + design review

**Shipped:**
- LEAN Python scaffold (uv, ruff, pyright, pytest, typer `scribe` CLI stub)
- `docs/DESIGN-REVIEW.md`: parallel architecture, feasibility, and fact-check review of the original PRD (`docs/PRD-original.md`)

**Decisions:**
- Python processing pipeline over a C#/WPF single app (portfolio consistency, Mac-testable; .NET 8 is out of support)
- Session folder is the contract between the recorder and the pipeline

- Re-scope: the core outputs are recording + transcript + screenshots + a deterministic `transcript.md`. LLM notes become an optional, deferred phase (the owner can use any LLM).
- No transcript slicing for notes. Model shortlist for the optional phase: Qwen3.5-9B, Granite 4.0-H-Tiny, Nemotron Nano 9B v2 (hybrid attention keeps the 64k KV cache at 0.3–1.1 GB). Small Llama models fit poorly.

**Next:**
- Choose the recorder: OBS + obs-websocket (recommended) vs a thin C# ScreenRecorderLib app
- Run the two Windows spikes (OBS clock and screenshots, whisper Vulkan on gfx1032)
- Milestone 1: pin the session-folder schema + fixtures
