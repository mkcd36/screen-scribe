"""Credential lookup, per the personal secrets control plane (`secrets` skill).

Resolution order: environment variable, then the OS keychain via `keyring` if it is
installed (macOS Keychain, Windows Credential Manager). Never settings.json or .env.
"""

from __future__ import annotations

import getpass
import os

OBS_PASSWORD_ENV = "SCRIBE_OBS_PASSWORD"  # noqa: S105 - env var name, not a value
OBS_KEYRING_SERVICE = "webinar-scribe-obs"


def obs_password() -> str:
    """OBS WebSocket password; "" means connect without authentication."""
    value = os.environ.get(OBS_PASSWORD_ENV)
    if value:
        return value
    try:
        import keyring  # pyright: ignore[reportMissingImports]  # optional dependency
    except ImportError:
        return ""
    try:
        return keyring.get_password(OBS_KEYRING_SERVICE, getpass.getuser()) or ""
    except Exception:  # no usable keychain backend is not fatal
        return ""
