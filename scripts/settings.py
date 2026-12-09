"""Tool and model paths. Never hardcode these elsewhere (see CLAUDE.md conventions).

Resolution order, later wins:
1. Defaults below (bare binary names resolved on PATH).
2. JSON file: $SCRIBE_SETTINGS, else the platform config dir
   (%APPDATA%/WebinarScribe/settings.json on Windows,
   ~/.config/webinar-scribe/settings.json elsewhere).
3. Environment variables SCRIBE_<FIELD_NAME_UPPER>, e.g. SCRIBE_WHISPER_MODEL.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, fields, replace
from pathlib import Path

from scripts.session import atomic_write_text


@dataclass(frozen=True)
class Settings:
    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"
    whisper_cli: str = "whisper-cli"
    whisper_model: str = ""  # path to ggml-large-v3-turbo.bin (required to transcribe)
    vad_model: str = ""  # path to ggml-silero-v6.2.0.bin (strongly recommended)
    language: str = "en"
    keep_wav: bool = False  # delete audio.wav after a successful transcription
    # Recorder (OBS via obs-websocket). The password is NOT a setting: see credentials.py.
    output_base: str = ""  # where session folders go; "" = ~/Videos/WebinarScribe
    obs_host: str = "localhost"
    obs_port: str = "4455"
    obs_source: str = ""  # source/scene to screenshot; "" = current program scene
    snap_hotkey: str = "ctrl+alt+s"  # global hotkey (Windows) to snap a slide
    snap_sound: bool = True  # play a click when a screenshot is saved
    remux_to_mp4: bool = True  # after Stop, remux OBS's .mkv to recording.mp4 (stream copy)


def default_settings_path() -> Path:
    override = os.environ.get("SCRIBE_SETTINGS")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        return base / "WebinarScribe" / "settings.json"
    return Path.home() / ".config" / "webinar-scribe" / "settings.json"


def _coerce(value: str, current: object) -> object:
    if isinstance(current, bool):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return value


def output_base(settings: Settings) -> Path:
    return (
        Path(settings.output_base)
        if settings.output_base
        else (Path.home() / "Videos" / "WebinarScribe")
    )


def load_settings(path: Path | None = None) -> Settings:
    settings = Settings()
    path = path or default_settings_path()
    known = {f.name for f in fields(Settings)}
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        settings = replace(settings, **{k: v for k, v in data.items() if k in known})
    env = {}
    for name in known:
        raw = os.environ.get(f"SCRIBE_{name.upper()}")
        if raw is not None:
            env[name] = _coerce(raw, getattr(settings, name))
    return replace(settings, **env) if env else settings


def update_settings(path: Path | None = None, **changes: object) -> Settings:
    """Write known fields into the settings file and return the loaded result.

    Unknown keys already in the file are kept. Env overrides still win on load.
    """
    known = {f.name for f in fields(Settings)}
    unknown = set(changes) - known
    if unknown:
        raise ValueError(f"unknown setting: {', '.join(sorted(unknown))}")
    path = path or default_settings_path()
    data: dict = {}
    if path.is_file():
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = loaded
    data.update(changes)
    atomic_write_text(path, json.dumps(data, indent=2) + "\n")
    return load_settings(path)
