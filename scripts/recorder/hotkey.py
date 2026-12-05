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
import time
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
    """Turn "ctrl+alt+s" into (modifiers | MOD_NOREPEAT, virtual-key code).

    Two modifiers and no other key, such as "ctrl+shift", returns virtual-key 0.
    Windows RegisterHotKey cannot watch that pair, so the listener polls it instead.
    """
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
    if mods == 0:
        raise ValueError(f"hotkey {spec!r} needs a modifier (a bare key would be swallowed)")
    if key is None:
        if mods.bit_count() != 2:
            raise ValueError(f"hotkey {spec!r} needs a key, or exactly two modifiers")
        return mods | MOD_NOREPEAT, 0
    return mods | MOD_NOREPEAT, key


def format_hotkey(spec: str) -> str:
    """Readable form, e.g. "ctrl+alt+s" -> "Ctrl+Alt+S", "ctrl+shift" -> "Ctrl+Shift"."""
    mods, _ = parse_hotkey(spec)
    parts = [label for bit, label in _MOD_LABELS if mods & bit]
    names = [t for t in _tokens(spec) if t not in _MODIFIERS]
    if names:
        name = names[0]
        parts.append(name.capitalize() if name == "space" else name.upper())
    return "+".join(parts)


class ModifierChord:
    """Fire once for a two-key modifier press, and stay quiet when a third key joins.

    A tap fires on release. Holding both keys fires once after `hold_s`, then waits
    until they are released before it can fire again. A third key during the press
    cancels it, so Ctrl+Shift+Esc still opens Task Manager without a screenshot.
    """

    def __init__(self, hold_s: float = 0.18) -> None:
        self.hold_s = hold_s
        self._armed_at: float | None = None
        self._latched = False
        self._cancelled = False

    def update(self, both: bool, other: bool, now: float) -> bool:
        if not both:
            fired = self._armed_at is not None and not self._latched and not self._cancelled
            self._armed_at = None
            self._latched = False
            self._cancelled = False
            return fired
        if other:
            self._cancelled = True
            return False
        if self._latched or self._cancelled:
            return False
        if self._armed_at is None:
            self._armed_at = now
            return False
        if now - self._armed_at >= self.hold_s:
            self._latched = True
            return True
        return False


# Virtual keys that are themselves modifiers. A "third key" is anything else held down.
_MOD_VKS = {
    MOD_CONTROL: (0x11,),  # VK_CONTROL, either side
    MOD_SHIFT: (0x10,),  # VK_SHIFT, either side
    MOD_ALT: (0x12,),  # VK_MENU, either side
    MOD_WIN: (0x5B, 0x5C),  # VK_LWIN, VK_RWIN
}
_MODIFIER_VKS = frozenset(vk for vks in _MOD_VKS.values() for vk in vks) | {
    0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5,  # left/right shift, ctrl, alt
}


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
        self._stop = threading.Event()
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
        self._stop.clear()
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
        self._stop.set()
        thread = self._thread
        if thread is None:
            return
        if thread.is_alive() and sys.platform == "win32" and self._vk != 0:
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
        if self._vk == 0:
            self._run_chord()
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

    def _run_chord(self) -> None:
        """Watch two modifiers. RegisterHotKey accepts the pair and then never reports it."""
        import ctypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
        user32.GetAsyncKeyState.restype = ctypes.c_ushort
        chord = ModifierChord()
        mask = self._mods & ~MOD_NOREPEAT
        self._ready.set()
        while not self._stop.is_set():
            both, other = _modifier_state(user32.GetAsyncKeyState, mask)
            if chord.update(both, other, time.monotonic()):
                try:
                    self._callback()
                except Exception:
                    log.exception("snap hotkey callback failed")
            self._stop.wait(0.02)


def _modifier_state(is_down: Callable[[int], int], mask: int) -> tuple[bool, bool]:
    """True when every modifier in `mask` is down, and whether some other key is too."""

    def down(vk: int) -> bool:
        return bool(is_down(vk) & 0x8000)

    both = all(any(down(vk) for vk in vks) for bit, vks in _MOD_VKS.items() if mask & bit)
    if not both:
        return False, False
    other_mod = any(
        any(down(vk) for vk in vks) for bit, vks in _MOD_VKS.items() if not (mask & bit)
    )
    other_key = any(down(vk) for vk in range(1, 255) if vk not in _MODIFIER_VKS)
    return True, other_mod or other_key
