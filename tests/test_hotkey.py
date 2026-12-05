import sys
import threading

import pytest

from scripts.recorder import hotkey
from scripts.recorder.hotkey import (
    MOD_ALT,
    MOD_CONTROL,
    MOD_NOREPEAT,
    MOD_SHIFT,
    MOD_WIN,
    HotkeyError,
    HotkeyListener,
    parse_hotkey,
)


def test_constants_match_microsoft_docs():
    assert (MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT) == (1, 2, 4, 8, 0x4000)
    assert hotkey.WM_HOTKEY == 0x0312
    assert hotkey.WM_QUIT == 0x0012


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("ctrl+alt+s", (MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x53)),
        ("  Ctrl + Alt + S ", (MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x53)),
        ("CONTROL+shift+5", (MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, 0x35)),
        ("win+alt+space", (MOD_WIN | MOD_ALT | MOD_NOREPEAT, 0x20)),
        ("ctrl+alt+shift+f24", (MOD_CONTROL | MOD_ALT | MOD_SHIFT | MOD_NOREPEAT, 0x87)),
        ("alt+f1", (MOD_ALT | MOD_NOREPEAT, 0x70)),
        ("alt+f12", (MOD_ALT | MOD_NOREPEAT, 0x7B)),
        ("s+ctrl", (MOD_CONTROL | MOD_NOREPEAT, 0x53)),
    ],
)
def test_parse_valid(spec, expected):
    assert parse_hotkey(spec) == expected


@pytest.mark.parametrize(
    "spec",
    [
        "s",
        "f9",
        "",
        "ctrl",
        "ctrl+",
        "ctrl+alt+shift",
        "ctrl+alt+banana",
        "ctrl+f25",
        "ctrl+f0",
        "ctrl+a+b",
    ],
)
def test_parse_invalid(spec):
    with pytest.raises(ValueError):  # noqa: PT011
        parse_hotkey(spec)


def test_available_matches_platform():
    assert hotkey.available() == (sys.platform == "win32")


@pytest.mark.skipif(sys.platform == "win32", reason="non-Windows behavior")
def test_start_fails_off_windows():
    listener = HotkeyListener("ctrl+alt+s", lambda: None)
    with pytest.raises(HotkeyError, match="only supported on Windows"):
        listener.start()
    listener.stop()  # safe no-op


def test_bad_spec_raises_at_construction():
    with pytest.raises(ValueError):  # noqa: PT011
        HotkeyListener("s", lambda: None)


def test_readable_name():
    assert hotkey.format_hotkey("ctrl+alt+s") == "Ctrl+Alt+S"
    assert hotkey.format_hotkey("control+shift+f24") == "Ctrl+Shift+F24"
    assert hotkey.format_hotkey("win+space") == "Win+Space"


def test_two_modifiers_are_a_hotkey():
    assert parse_hotkey("ctrl+shift") == (MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, 0)
    assert hotkey.format_hotkey("ctrl+shift") == "Ctrl+Shift"


def test_modifier_chord_fires_on_a_clean_tap_and_ignores_a_third_key():
    chord = hotkey.ModifierChord(hold_s=0.2)
    assert chord.update(True, False, 0.0) is False
    assert chord.update(False, False, 0.05) is True  # released before a third key
    assert chord.update(True, False, 1.0) is False
    assert chord.update(True, True, 1.05) is False  # a letter joined the chord
    assert chord.update(False, False, 1.10) is False


@pytest.mark.skipif(sys.platform != "win32", reason="needs Win32")
def test_two_modifier_listener_starts_and_stops():
    with HotkeyListener("ctrl+shift", lambda: None) as listener:
        assert listener.running
    assert not listener.running


def test_modifier_chord_fires_once_when_held():
    chord = hotkey.ModifierChord(hold_s=0.2)
    assert chord.update(True, False, 0.0) is False
    assert chord.update(True, False, 0.2) is True
    assert chord.update(True, False, 0.4) is False
    assert chord.update(False, False, 0.5) is False


@pytest.mark.skipif(sys.platform != "win32", reason="needs Win32 RegisterHotKey")
def test_register_and_stop_cleanly():
    with HotkeyListener("ctrl+alt+shift+f24", lambda: None) as listener:
        assert listener.running
    assert not listener.running


@pytest.mark.skipif(sys.platform != "win32", reason="needs Win32 RegisterHotKey")
def test_duplicate_registration_fails():
    with HotkeyListener("ctrl+alt+shift+f23", lambda: None):
        second = HotkeyListener("ctrl+alt+shift+f23", lambda: None)
        with pytest.raises(HotkeyError, match="already used by another app"):
            second.start()


def test_listener_is_a_thread_safe_object():
    # Constructing must not start anything.
    before = threading.active_count()
    HotkeyListener("ctrl+alt+s", lambda: None)
    assert threading.active_count() == before
