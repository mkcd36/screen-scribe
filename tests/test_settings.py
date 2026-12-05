import json

from scripts.settings import Settings, load_settings


def test_defaults_when_no_file(tmp_path, monkeypatch):
    for k in ("SCRIBE_WHISPER_MODEL", "SCRIBE_KEEP_WAV", "SCRIBE_SETTINGS"):
        monkeypatch.delenv(k, raising=False)
    assert load_settings(tmp_path / "missing.json") == Settings()


def test_file_then_env_override(tmp_path, monkeypatch):
    cfg = tmp_path / "settings.json"
    cfg.write_text(json.dumps({"whisper_model": "/m/a.bin", "unknown": 1, "keep_wav": False}))
    monkeypatch.setenv("SCRIBE_WHISPER_MODEL", "/m/b.bin")
    monkeypatch.setenv("SCRIBE_KEEP_WAV", "true")
    s = load_settings(cfg)
    assert s.whisper_model == "/m/b.bin"
    assert s.keep_wav is True
