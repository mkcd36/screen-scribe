"""Global snap hotkey (default Ctrl+Alt+S) using Win32 RegisterHotKey.

Replaces the rejected Ctrl+Click mouse hook (see docs/DESIGN-REVIEW.md).
Windows only; elsewhere `available()` is False and `start()` raises HotkeyError so
the CLI can fall back to keyboard input in the terminal.

Win32 facts (learn.microsoft.com):
- RegisterHotKey(hWnd, id, fsModifiers, vk); with hWnd NULL the hotkey belongs to the
  calling thread and WM_HOTKEY lands in that thread's queue, so register and pump on
  one thread:
  https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-registerhotkey
- WM_HOTKEY = 0x0312:
  https://learn.microsoft.com/en-us/windows/win32/inputdev/wm-hotkey
- PostThreadMessageW wakes GetMessageW on another thread:
  https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-postthreadmessagew
- UnregisterHotKey:
  https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-unregisterhotkey
"""

from __future__ import annotations

import logging
import sys
import threading
from collections.abc import Callable
from types import TracebackType

log = logging.getLogger(__name__)

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
PM_NOREMOVE = 0x0000
ERROR_HOTKEY_ALREADY_REGISTERED = 1409

_HOTKEY_ID = 0x5CB1  # arbitrary, unique within this thread
_START_TIMEOUT_S = 5.0
_STOP_TIMEOUT_S = 5.0

_MODIFIERS = {
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "alt": MOD_ALT,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
}
_MOD_LABELS = ((MOD_CONTROL, "Ctrl"), (MOD_ALT, "Alt"), (MOD_SHIFT, "Shift"), (MOD_WIN, "Win"))


class HotkeyError(RuntimeError):
    """The hotkey cannot be registered or is not supported here."""


def _tokens(spec: str) -> list[str]:
    return [t.strip().lower() for t in spec.split("+")]


def _key_code(name: str) -> int | None:
    if name == "space":
        return 0x20
    if len(name) == 1 and name.isascii() and name.isalnum():
        return ord(name.upper())
    if name.startswith("f") and name[1:].isdigit() and name[1:].isascii():
        n = int(name[1:])
        if 1 <= n <= 24:
            return 0x70 + n - 1
    return None


def parse_hotkey(spec: str) -> tuple[int, int]:
    """Turn "ctrl+alt+s" into (modifiers | MOD_NOREPEAT, virtual-key code)."""
    mods = 0
    key: int | None = None
    for token in _tokens(spec):
        if token in _MODIFIERS:
            mods |= _MODIFIERS[token]
            continue
        code = _key_code(token)
        if code is None:
            raise ValueError(f"unknown key {token!r} in hotkey {spec!r}")
        if key is not None:
            raise ValueError(f"hotkey {spec!r} has more than one non-modifier key")
        key = code
    if key is None:
        raise ValueError(f"hotkey {spec!r} has no key")
    if mods == 0:
        raise ValueError(f"hotkey {spec!r} needs a modifier (a bare key would be swallowed)")
    return mods | MOD_NOREPEAT, key


def format_hotkey(spec: str) -> str:
    """Readable form, e.g. "ctrl+alt+s" -> "Ctrl+Alt+S"."""
    mods, _ = parse_hotkey(spec)
    parts = [label for bit, label in _MOD_LABELS if mods & bit]
    name = next(t for t in _tokens(spec) if t not in _MODIFIERS)
    parts.append(name.capitalize() if name == "space" else name.upper())
    return "+".join(parts)


def available() -> bool:
    return sys.platform == "win32"


class HotkeyListener:
    """Calls `callback` on the listener thread each time the hotkey is pressed."""

    def __init__(self, spec: str, callback: Callable[[], None]) -> None:
        self._mods, self._vk = parse_hotkey(spec)
        self._label = format_hotkey(spec)
        self._callback = callback
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._error: HotkeyError | None = None
        self._thread_id = 0

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if not available():
            raise HotkeyError("global hotkeys are only supported on Windows")
        if self.running:
            return
        self._ready.clear()
        self._error = None
        self._thread = threading.Thread(target=self._run, name="snap-hotkey", daemon=True)
        self._thread.start()
        if not self._ready.wait(_START_TIMEOUT_S):
            raise HotkeyError(f"timed out registering {self._label}")
        if self._error is not None:
            self._thread.join(_STOP_TIMEOUT_S)
            self._thread = None
            raise self._error

    def stop(self) -> None:
        thread = self._thread
        if thread is None:
            return
        if thread.is_alive() and sys.platform == "win32":
            import ctypes

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        thread.join(_STOP_TIMEOUT_S)
        self._thread = None

    def __enter__(self) -> HotkeyListener:
        self.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.stop()

    def _run(self) -> None:
        """Thread body: register, pump messages, unregister. Same thread throughout."""
        if sys.platform != "win32":
            return
        import ctypes
        from ctypes import wintypes

        class Msg(ctypes.Structure):
            _fields_ = (
                ("hwnd", wintypes.HWND),
                ("message", wintypes.UINT),
                ("wParam", wintypes.WPARAM),
                ("lParam", wintypes.LPARAM),
                ("time", wintypes.DWORD),
                ("pt", wintypes.POINT),
            )

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.RegisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
        user32.RegisterHotKey.restype = wintypes.BOOL
        user32.UnregisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int)
        user32.GetMessageW.argtypes = (
            ctypes.POINTER(Msg),
            wintypes.HWND,
            wintypes.UINT,
            wintypes.UINT,
        )
        user32.GetMessageW.restype = ctypes.c_int
        user32.PeekMessageW.argtypes = (
            ctypes.POINTER(Msg),
            wintypes.HWND,
            wintypes.UINT,
            wintypes.UINT,
            wintypes.UINT,
        )
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD

        msg = Msg()
        # Force the thread's message queue to exist before anyone posts WM_QUIT to it.
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)
        self._thread_id = kernel32.GetCurrentThreadId()

        if not user32.RegisterHotKey(None, _HOTKEY_ID, self._mods, self._vk):
            code = ctypes.get_last_error()
            if code == ERROR_HOTKEY_ALREADY_REGISTERED:
                self._error = HotkeyError(
                    f"{self._label} is already used by another app; "
                    "set snap_hotkey in settings.json"
                )
            else:
                self._error = HotkeyError(
                    f"could not register {self._label} (Win32 error {code}); "
                    "set snap_hotkey in settings.json"
                )
            self._ready.set()
            return
        self._ready.set()

        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam == _HOTKEY_ID:
                    try:
                        self._callback()
                    except Exception:
                        log.exception("snap hotkey callback failed")
        finally:
            user32.UnregisterHotKey(None, _HOTKEY_ID)
