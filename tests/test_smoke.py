"""Smoke tests: the harness works and the CLI imports. Delete once real tests exist."""

from typer.testing import CliRunner

from scripts.cli import app


def test_fixtures_available(tmp_output):
    assert tmp_output.exists()


def test_cli_version():
    result = CliRunner().invoke(app, ["version"])
    assert result.exit_code == 0
    assert "webinar-scribe" in result.output


def test_cli_process_reports_missing_recording_cleanly(tmp_path):
    (tmp_path / "s").mkdir()
    result = CliRunner().invoke(app, ["process", str(tmp_path / "s")])
    assert result.exit_code == 1
    assert "error:" in result.output


def test_cli_doctor_fails_without_model(monkeypatch, tmp_path):
    monkeypatch.setenv("SCRIBE_SETTINGS", str(tmp_path / "none.json"))
    monkeypatch.delenv("SCRIBE_WHISPER_MODEL", raising=False)
    result = CliRunner().invoke(app, ["doctor"])
    assert result.exit_code == 1
    assert "whisper model" in result.output
