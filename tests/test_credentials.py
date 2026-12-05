import sys
import types

from scripts import credentials


def test_env_wins(monkeypatch):
    monkeypatch.setenv("SCRIBE_OBS_PASSWORD", "from-env")
    assert credentials.obs_password() == "from-env"


def test_keyring_used_when_env_missing(monkeypatch):
    monkeypatch.delenv("SCRIBE_OBS_PASSWORD", raising=False)
    fake = types.SimpleNamespace(get_password=lambda service, user: f"kr:{service}")
    monkeypatch.setitem(sys.modules, "keyring", fake)
    assert credentials.obs_password() == "kr:webinar-scribe-obs"


def test_no_keyring_means_no_auth(monkeypatch):
    monkeypatch.delenv("SCRIBE_OBS_PASSWORD", raising=False)
    monkeypatch.setitem(sys.modules, "keyring", None)  # import raises ImportError
    assert credentials.obs_password() == ""
