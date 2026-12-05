"""Smoke tests: the harness works and the CLI imports. Delete once real tests exist."""

from typer.testing import CliRunner

from scripts.cli import app


def test_fixtures_available(tmp_output):
    assert tmp_output.exists()


def test_cli_version():
    result = CliRunner().invoke(app, ["version"])
    assert result.exit_code == 0
    assert "webinar-scribe" in result.output
