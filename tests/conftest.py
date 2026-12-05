"""Shared pytest fixtures for webinar-scribe tests."""

from pathlib import Path

import pytest


@pytest.fixture
def tmp_output(tmp_path: Path) -> Path:
    """A throwaway output directory for tests."""
    out = tmp_path / "output"
    out.mkdir()
    return out
