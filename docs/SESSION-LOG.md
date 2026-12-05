# Session Log

## Lean Wrap — 2026-12-05

### Shipped
- Recorder: `scribe record` / `scribe recover` over OBS (PRs 4–5), live-tested on macOS: pause confirmation, OBS record-directory restore after a crash, stop waits for the file.
- Quiet processing output and spike 1 answered: OBS's clock skips paused time, so slide times are video positions (PR 6).
- Windows setup fixes from the first install on the RX 6600 XT PC (PR 7); later commits from the PC: two-modifier hotkey, Scribe page, rename to `screen-scribe`, repo made public.
- Public-repo audit: no secrets, recordings, models or real paths. Personal Gmail (11 commits) and full name (LICENSE) removed by rewriting history and recreating the repo; old SHAs no longer resolve on GitHub. GitHub email set to private.
- README step 7: the repo is public, so cloning needs no sign-in; set a noreply identity before committing.

### Ideas
- (none)

### Decisions / Choices Made
- Public identity is the GitHub handle `mkcd36` and its noreply address, never the full name or personal email.
- Rebuilt the repo (delete + recreate) rather than force-push: PR refs would have kept the old commits reachable. The 7 PR pages were dropped.

### Next
- Spike 2 on the Windows PC: 10 min of audio with large-v3-turbo + VAD on Vulkan, speed and VRAM, record the whisper.cpp commit. parked: DESIGN-REVIEW spike 2, owner mkcd36, next PC session.

### Lean Retro
- **Worked:** fresh-clone audit of every commit plus PR bodies found the one real exposure; the guarded rebuild script (checks the remote SHA and the clean copy before deleting) made an irreversible step safe to hand over.
- **Didn't:** personal email and full name reached a public repo, because the scaffold defaults the copyright holder to the full name and the Windows PC had no git identity set; separately, I handed over `gh auth refresh` without `env -u GH_TOKEN`, because I didn't account for the token exported in the shell.
- **Going forward:** personal repos use the GitHub handle and noreply address from the first commit; any `gh auth` command handed to the user is prefixed with `env -u GH_TOKEN -u GITHUB_TOKEN`.

### Codify
| Correction / incident | Root cause | Target | Applied? |
|---|---|---|---|
| Full name in LICENSE (user: "use the GitHub ID") | project-scaffold defaults copyright holder to the full name | memory + skill:project-scaffold (default to GitHub handle) | memory yes; skill edit parked: needs owner sign-off, 2026-12-05 |
| Gmail on 11 public commits | PC git identity unset; GitHub email public | GitHub email private + block CLI pushes; repo-local identity on PC; README step 7 | yes |
| `gh auth refresh` failed on GH_TOKEN | token exported in shell overrides stored login | memory | yes |
| OBS password typed at the shell prompt | hidden keyring prompt looks like nothing happened | password rotated, `unset HISTFILE`; skill:secrets hand-off note | rotation yes; skill note parked: needs owner sign-off, 2026-12-05 |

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
