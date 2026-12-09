import json

from scripts.settings import Settings, load_settings, update_settings


def test_defaults_when_no_file(tmp_path, monkeypatch):
    for k in ("SCRIBE_WHISPER_MODEL", "SCRIBE_KEEP_WAV", "SCRIBE_SETTINGS"):
        monkeypatch.delenv(k, raising=False)
    assert load_settings(tmp_path / "missing.json") == Settings()


def test_screenshot_sound_defaults_on_and_can_be_saved(tmp_path, monkeypatch):
    monkeypatch.delenv("SCRIBE_SNAP_SOUND", raising=False)
    cfg = tmp_path / "settings.json"
    cfg.write_text(json.dumps({"snap_hotkey": "ctrl+shift", "keep_this": True}))
    assert load_settings(cfg).snap_sound is True
    saved = update_settings(snap_sound=False, path=cfg)
    assert saved.snap_sound is False
    data = json.loads(cfg.read_text())
    assert data["snap_hotkey"] == "ctrl+shift"
    assert data["keep_this"] is True
    assert data["snap_sound"] is False
    assert load_settings(cfg).snap_sound is False


def test_file_then_env_override(tmp_path, monkeypatch):
    cfg = tmp_path / "settings.json"
    cfg.write_text(json.dumps({"whisper_model": "/m/a.bin", "unknown": 1, "keep_wav": False}))
    monkeypatch.setenv("SCRIBE_WHISPER_MODEL", "/m/b.bin")
    monkeypatch.setenv("SCRIBE_KEEP_WAV", "true")
    s = load_settings(cfg)
    assert s.whisper_model == "/m/b.bin"
    assert s.keep_wav is True
