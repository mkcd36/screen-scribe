# WebinarScribe

Record long-form training webinars and turn them into a transcript, timestamped slide captures, and Markdown study notes, **100% locally** (whisper.cpp + a local LLM).

## Status

**Design reviewed, not started.** Scaffolded 2026-12-04. See [`docs/DESIGN-REVIEW.md`](docs/DESIGN-REVIEW.md).

## Planned usage

```bash
uv sync
uv run scribe process ~/Videos/WebinarScribe/2026-12-04_1830_AWS_Networking_101
uv run scribe process ./some-webinar.mp4 --from notes
```

## Session folder

```
2026-12-04_1830_AWS_Networking_101/
├── session.json        # stage status, pause intervals, clock anchor
├── recording.mp4
├── bookmarks.jsonl     # one JSON line per slide snap
├── slides/slide_0007_00-14-32.png
├── transcript.srt / transcript.txt / transcript.json
└── notes.md            # study notes with slides placed by timestamp
```

## Requirements

- Python 3.12 and [uv](https://docs.astral.sh/uv/)
- `ffmpeg`, `whisper-cli` ([whisper.cpp](https://github.com/ggml-org/whisper.cpp)), and `llama-server` ([llama.cpp](https://github.com/ggml-org/llama.cpp))
- On Windows with an AMD GPU, build whisper.cpp with `-DGGML_VULKAN=1`. No official Vulkan binaries are published.

## Layout

```
webinar-scribe/
├── docs/        Design review, original PRD, session log
├── scripts/     Python package (the scribe CLI and pipeline stages)
├── tests/       Pytest tests + synthetic fixtures
├── outputs/     Dated generated deliverables
├── archive/     Superseded material
└── assets/      Inputs and media
```

## License

MIT
