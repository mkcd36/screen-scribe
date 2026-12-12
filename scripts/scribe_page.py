#!/usr/bin/env python3
"""Scribe: a local page that records the screen or one window. No terminal.

OBS must be open. The page turns the matching OBS source on. A two-modifier
hotkey such as ctrl+shift (settings `snap_hotkey`) saves a screenshot.

    uv run python scripts/scribe_page.py
    uv run python scripts/scribe_page.py --no-browser
"""

from __future__ import annotations

import argparse
import atexit
import contextlib
import io
import json
import math
import os
import re
import secrets
import socket
import struct
import subprocess
import sys
import threading
import traceback
import urllib.parse
import wave
import webbrowser
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OBS_EXE = Path(r"C:\Program Files\obs-studio\bin\64bit\obs64.exe")
SCREEN = "Screen"
WINDOW = "Window Capture"
METHOD_WGC = 2  # Modern (WGC): the window itself, even when another app covers it
PRIORITY_CLASS = 0  # same window type, so Zoom's home window is not substituted
ZOOM_POLL_S = 1.0
ZOOM_GONE_POLLS = 5  # window must stay gone for 5s before the recording stops
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from scripts import media  # noqa: E402
from scripts.credentials import obs_password  # noqa: E402
from scripts.pipeline import PipelineError  # noqa: E402
from scripts.pipeline import run as run_pipeline  # noqa: E402
from scripts.recorder import RecorderError, hotkey  # noqa: E402
from scripts.recorder.controller import RecordingSession  # noqa: E402
from scripts.recorder.obs import connect_obs  # noqa: E402
from scripts.session import SessionPaths, load_session  # noqa: E402
from scripts.settings import load_settings, output_base, update_settings  # noqa: E402

UI_FILE = Path(__file__).resolve().parent / "scribe_page.html"
DEFAULT_PORT = 8771
TOKEN = secrets.token_urlsafe(24)
_LOCK = threading.RLock()


def log(*parts: object) -> None:
    if sys.stdout is None:
        return
    with contextlib.suppress(Exception):
        print(*parts, flush=True)


def _inside(path: Path, base: Path) -> bool:
    try:
        path.resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False


def _field(obj: object, key: str):
    if isinstance(obj, dict):
        return obj.get(key)
    return getattr(obj, key, None)


def monitors_of(client) -> list[dict]:
    props = client.get_input_properties_list_property_items(SCREEN, "monitor_id")
    found = []
    for item in props.property_items:
        value = _field(item, "itemValue")
        label = _field(item, "itemName") or ""
        if not value or value == "DUMMY":
            continue
        found.append({"id": value, "name": label})
    return found


def fit_transform(width: int, height: int) -> dict:
    """Place a source in the canvas without leaving it on another monitor's coordinates."""
    return {
        "positionX": 0.0,
        "positionY": 0.0,
        "boundsType": "OBS_BOUNDS_SCALE_INNER",
        "boundsWidth": float(width),
        "boundsHeight": float(height),
        "boundsAlignment": 0,
        "cropLeft": 0,
        "cropTop": 0,
        "cropRight": 0,
        "cropBottom": 0,
    }


def fit_item(client, scene: str, item_id: int) -> None:
    video = client.get_video_settings()
    client.set_scene_item_transform(
        scene, item_id, fit_transform(int(video.base_width), int(video.base_height))
    )


def use_whole_screen(client, monitor_id: str = "") -> dict:
    """Show the monitor, and hide Window Capture so a black window cannot cover it."""
    scene = client.get_current_program_scene().current_program_scene_name
    kinds = {
        _field(item, "inputName"): _field(item, "inputKind")
        for item in client.get_input_list().inputs
    }
    if SCREEN not in kinds:
        client.create_input(scene, SCREEN, "monitor_capture", {}, True)
    elif kinds[SCREEN] != "monitor_capture":
        raise RuntimeError(f"OBS already has a source named {SCREEN} that is not a screen capture.")
    for item in client.get_scene_item_list(scene).scene_items:
        name = _field(item, "sourceName")
        item_id = _field(item, "sceneItemId")
        if name == SCREEN:
            client.set_scene_item_enabled(scene, item_id, True)
            fit_item(client, scene, item_id)
        elif kinds.get(name) == "window_capture":
            client.set_scene_item_enabled(scene, item_id, False)
    monitors = monitors_of(client)
    current = (_field(client.get_input_settings(SCREEN).input_settings, "monitor_id") or "")
    chosen = monitor_id or current
    if chosen in ("", "DUMMY") or not any(m["id"] == chosen for m in monitors):
        chosen = monitors[0]["id"] if monitors else ""
    if chosen:
        client.set_input_settings(SCREEN, {"monitor_id": chosen, "capture_cursor": True}, True)
    return {"monitors": monitors, "monitor_id": chosen}


def windows_of(client) -> list[dict]:
    props = client.get_input_properties_list_property_items(WINDOW, "window")
    found = []
    for item in props.property_items:
        value = _field(item, "itemValue") or ""
        label = _field(item, "itemName") or value
        if not value:
            continue
        found.append({"id": value, "name": label})
    return found


def _kinds(client) -> dict:
    return {
        _field(item, "inputName"): _field(item, "inputKind")
        for item in client.get_input_list().inputs
    }


def _scene_name(client) -> str:
    return client.get_current_program_scene().current_program_scene_name


def use_window(client, window_id: str = "") -> dict:
    """Record one app. Other windows may cover it; they are not in the video."""
    scene = _scene_name(client)
    kinds = _kinds(client)
    if WINDOW not in kinds:
        client.create_input(
            scene,
            WINDOW,
            "window_capture",
            {"method": METHOD_WGC, "priority": PRIORITY_CLASS, "cursor": True},
            True,
        )
    windows = windows_of(client)
    current = _field(client.get_input_settings(WINDOW).input_settings, "window") or ""
    chosen = window_id if any(item["id"] == window_id for item in windows) else ""
    if not chosen and any(item["id"] == current for item in windows):
        chosen = current
    if not chosen and windows:
        chosen = windows[0]["id"]
    if not chosen:
        raise RuntimeError("Open the app first, then pick its window.")
    client.set_input_settings(
        WINDOW,
        {"window": chosen, "method": METHOD_WGC, "priority": PRIORITY_CLASS, "cursor": True},
        True,
    )
    for item in client.get_scene_item_list(scene).scene_items:
        name = _field(item, "sourceName")
        item_id = _field(item, "sceneItemId")
        if name == WINDOW:
            client.set_scene_item_enabled(scene, item_id, True)
            fit_item(client, scene, item_id)
        elif name == SCREEN or kinds.get(name) == "monitor_capture":
            client.set_scene_item_enabled(scene, item_id, False)
    return {"windows": windows, "window_id": chosen}


def read_capture(client) -> dict:
    """What OBS is showing right now. Does not change it."""
    scene = _scene_name(client)
    kinds = _kinds(client)
    enabled = {
        _field(item, "sourceName"): bool(_field(item, "sceneItemEnabled"))
        for item in client.get_scene_item_list(scene).scene_items
    }
    monitors = monitors_of(client) if SCREEN in kinds else []
    monitor_id = ""
    if SCREEN in kinds:
        monitor_id = _field(client.get_input_settings(SCREEN).input_settings, "monitor_id") or ""
    windows = windows_of(client) if WINDOW in kinds else []
    window_id = ""
    if WINDOW in kinds:
        window_id = _field(client.get_input_settings(WINDOW).input_settings, "window") or ""
    mode = "window" if enabled.get(WINDOW) and not enabled.get(SCREEN) else "screen"
    return {
        "mode": mode,
        "monitors": monitors,
        "monitor_id": monitor_id,
        "windows": windows,
        "window_id": window_id,
    }


_SEGMENT_PREFIX = re.compile(r"^\[\d{2}:\d{2}:\d{2}\.\d{3} --> [^\]]+\]\s*")
_SEGMENT_END = re.compile(
    r"^\[\d{2}:\d{2}:\d{2}\.\d+\s+-->\s+(\d{2}):(\d{2}):(\d{2})\.\d+"
)
_WHISPER_PCT = re.compile(r"progress\s*=\s*(\d{1,3})\s*%")


def shutter_wav() -> bytes:
    """A short camera click: a noise tick plus a fast decay, about 60 ms."""
    rate = 22050
    frames = int(rate * 0.06)
    samples = bytearray()
    for i in range(frames):
        t = i / rate
        env = math.exp(-t * 55)
        tone = math.sin(2 * math.pi * 1850 * t) * 0.55
        tone += math.sin(2 * math.pi * 740 * t) * 0.35
        unit = ((i * 1103515245 + 12345) & 0x7FFFFFFF) / 0x7FFFFFFF
        noise = (unit * 2 - 1) * (0.5 if t < 0.004 else 0.05)
        sample = max(-1.0, min(1.0, (tone + noise) * env))
        samples += struct.pack("<h", int(sample * 32767))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as clip:
        clip.setnchannels(1)
        clip.setsampwidth(2)
        clip.setframerate(rate)
        clip.writeframes(samples)
    return buf.getvalue()


_SHUTTER = shutter_wav()


def _notify_webinar_ended() -> None:
    """A system sound, separate from the screenshot click, so the end is audible."""
    if sys.platform != "win32":
        return
    import winsound

    try:
        winsound.MessageBeep(winsound.MB_ICONASTERISK)
    except RuntimeError:
        return


def play_shutter() -> None:
    """Play the screenshot click. Returns immediately. A sound failure does not fail the snap."""
    if sys.platform != "win32":
        return
    import winsound

    try:
        winsound.PlaySound(
            _SHUTTER,
            winsound.SND_MEMORY | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
        )
    except RuntimeError:
        return


def is_zoom_meeting(window_id: str) -> bool:
    """The Zoom desktop app's meeting window. The title may be the webinar name."""
    class_at = window_id.rfind(":")
    title_at = window_id.rfind(":", 0, class_at)
    if title_at < 0 or class_at < 0:
        return False
    klass = window_id[title_at + 1 : class_at]
    exe = window_id[class_at + 1 :]
    return exe.lower() == "zoom.exe" and klass == "ConfMultiTabContentWndClass"


def zoom_meeting_visible(windows: list[tuple[str, bool, bool, int, int]]) -> bool:
    """True only for a Zoom meeting window that is on screen. Hidden leftovers do not count."""
    for klass, visible, iconic, width, height in windows:
        if klass != "ConfMultiTabContentWndClass":
            continue
        if visible and not iconic and width > 0 and height > 0:
            return True
    return False


def window_misses(present: bool | None, misses: int) -> tuple[int, bool]:
    """Count checks where the meeting window is gone. An unreadable list resets the count."""
    if present is None or present:
        return 0, False
    misses += 1
    return misses, misses >= ZOOM_GONE_POLLS


def zoom_ended_copy(title: str) -> tuple[str, str]:
    name = title.strip() or "this recording"
    return (
        f'The Zoom webinar ended, so "{name}" stopped.',
        "The transcript is being written. You can start a new recording once it is done.",
    )


def progress_line(line: str) -> str:
    """Drop the whisper timestamp so a status line reads as a sentence."""
    return _SEGMENT_PREFIX.sub("", line).strip()


def status_copy(phase: str, title: str, hotkey: str) -> tuple[str, str]:
    """Headline and submessage for a phase. The headline stays put while work continues."""
    name = title.strip() or "this recording"
    if phase == "recording":
        return (
            f'Recording "{name}".',
            f"Press {hotkey} for a screenshot. Press Stop when you are done.",
        )
    if phase == "paused":
        return (
            f'"{name}" is paused.',
            "Press Resume to continue, or Stop to finish and transcribe.",
        )
    if phase == "saving":
        return (
            f'Saving "{name}".',
            "Recording has stopped. The transcript starts once the video is saved.",
        )
    if phase == "transcribing":
        return (
            f'You were recording "{name}". It is now being transcribed.',
            "You can start a new recording once the transcript is done.",
        )
    if phase == "done":
        return (
            f'"{name}" is ready.',
            "The video, screenshots, and transcript are in the folder. "
            "You can start a new recording.",
        )
    return ("", "")


def _raise_percent(engine, pct: int) -> None:
    current = engine.transcribe_pct
    engine.transcribe_pct = pct if current is None else max(current, pct)


def apply_tool_line(engine, line: str) -> None:
    """Keep the latest spoken line, and move the bar forward from whisper's position."""
    reported = _WHISPER_PCT.search(line)
    if reported:
        _raise_percent(engine, max(0, min(100, int(reported.group(1)))))
        return
    end = _SEGMENT_END.match(line)
    total = engine.transcribe_total_s
    if end is not None and total:
        heard = int(end.group(1)) * 3600 + int(end.group(2)) * 60 + int(end.group(3))
        _raise_percent(engine, max(0, min(99, int(heard / total * 100))))
    text = progress_line(line)
    if text:
        engine.progress = text


def apply_capture(client, mode: str, monitor_id: str = "", window_id: str = "") -> dict:
    if mode == "window":
        info = use_window(client, window_id)
        info["mode"] = "window"
        info["monitors"] = monitors_of(client) if SCREEN in _kinds(client) else []
        info["monitor_id"] = monitor_id
        return info
    info = use_whole_screen(client, monitor_id)
    info["mode"] = "screen"
    info["windows"] = windows_of(client) if WINDOW in _kinds(client) else []
    info["window_id"] = window_id
    return info


class Engine:
    def __init__(self) -> None:
        self.phase = "idle"
        self.title = ""
        self.message = "Open OBS, then choose the whole screen or one window."
        self.detail = ""
        self.progress = ""
        self.transcribe_pct = None
        self.transcribe_total_s = None
        self.folder = ""
        self.transcript = ""
        self.snaps = 0
        self.snap_sound = load_settings().snap_sound
        self.elapsed_s: float | None = None
        self.obs_ok = False
        self.obs_detail = "Not checked yet."
        self.mode = "screen"
        self.monitors: list[dict] = []
        self.monitor_id = ""
        self.windows: list[dict] = []
        self.window_id = ""
        self._obs_checked = 0.0
        self._recorder = None
        self._session: RecordingSession | None = None
        self._listener: hotkey.HotkeyListener | None = None
        self._settings = None
        self._zoom_watch: threading.Event | None = None
        self._zoom_misses = 0

    def _hotkey_label(self) -> str:
        settings = self._settings or load_settings()
        try:
            return hotkey.format_hotkey(settings.snap_hotkey)
        except ValueError:
            return settings.snap_hotkey

    def view(self) -> dict:
        with _LOCK:
            self._refresh_elapsed()
            return {
                "app": "webinar",
                "phase": self.phase,
                "title": self.title,
                "message": self.message,
                "detail": self.detail,
                "progress": self.progress,
                "transcribe_pct": self.transcribe_pct,
                "folder": self.folder,
                "transcript": self.transcript,
                "snaps": self.snaps,
                "snap_sound": self.snap_sound,
                "elapsed_s": self.elapsed_s,
                "obs": self.obs_ok,
                "obs_detail": self.obs_detail,
                "hotkey": self._hotkey_label(),
                "mode": self.mode,
                "monitors": self.monitors,
                "monitor_id": self.monitor_id,
                "windows": self.windows,
                "window_id": self.window_id,
            }

    def _refresh_elapsed(self) -> None:
        if self._recorder is None or self.phase not in {"recording", "paused"}:
            return
        try:
            status = self._recorder.status()
        except RecorderError as exc:
            self.message = str(exc)
            return
        self.elapsed_s = status.duration_s
        self.phase = "paused" if status.paused else "recording" if status.active else self.phase

    def _client(self):
        if self._recorder is not None:
            return self._recorder._client
        return None

    def check_obs(self, *, force: bool = False) -> None:
        import time

        with _LOCK:
            if self._recorder is not None:
                self.obs_ok = True
                self.obs_detail = "Connected. This page is recording."
                return
            if not force and time.monotonic() - self._obs_checked < 3:
                return
            self._obs_checked = time.monotonic()
        try:
            recorder = connect_obs(load_settings(), obs_password())
        except RecorderError as exc:
            with _LOCK:
                self.obs_ok = False
                self.obs_detail = str(exc)
            return
        try:
            info = read_capture(recorder._client)
        except Exception as exc:
            info = None
            log(f"could not read the capture source: {exc}")
        finally:
            recorder.close()
        with _LOCK:
            self.obs_ok = True
            if info is not None:
                self.mode = info["mode"]
                self.monitors = info["monitors"]
                self.monitor_id = info["monitor_id"]
                self.windows = info["windows"]
                self.window_id = info["window_id"]
            self.obs_detail = "OBS is open. Press Start. Do not press Record in OBS."

    def open_obs(self) -> str:
        if not OBS_EXE.is_file():
            raise FileNotFoundError(f"OBS was not found at {OBS_EXE}")
        if _obs_running():
            self.check_obs(force=True)
            return "OBS is already open."
        subprocess.Popen([str(OBS_EXE)], cwd=str(OBS_EXE.parent))
        with _LOCK:
            self.obs_ok = False
            self.obs_detail = "OBS is opening. Wait until its window is up, then press Start."
        return self.obs_detail

    def prepare_capture(self, mode: str, monitor_id: str = "", window_id: str = "") -> dict:
        if mode not in {"screen", "window"}:
            raise ValueError("Choose the whole screen or one window.")
        with _LOCK:
            if self.phase in {"recording", "paused", "saving", "transcribing"}:
                raise RuntimeError("Stop the recording before changing what is captured.")
            owned = self._recorder
        if owned is not None:
            info = apply_capture(owned._client, mode, monitor_id, window_id)
        else:
            recorder = connect_obs(load_settings(), obs_password())
            try:
                info = apply_capture(recorder._client, mode, monitor_id, window_id)
            finally:
                recorder.close()
        with _LOCK:
            self.mode = info["mode"]
            self.monitors = info["monitors"]
            self.monitor_id = info["monitor_id"]
            self.windows = info["windows"]
            self.window_id = info["window_id"]
            self.obs_ok = True
            if info["mode"] == "window" and is_zoom_meeting(info["window_id"]):
                self.message = (
                    "That Zoom webinar is selected. Other apps can cover it "
                    "and stay out of the video. If its window closes, "
                    "Scribe stops the recording."
                )
            elif info["mode"] == "window":
                self.message = (
                    "That window is selected. Other apps can cover it "
                    "and will stay out of the video. Leave the window open."
                )
            else:
                self.message = (
                    "The whole screen is selected. "
                    "Anything you put on that monitor is recorded."
                )
        return self.view()

    def start(self, title: str) -> dict:
        title = title.strip()
        if not title:
            raise ValueError("Type a title first.")
        with _LOCK:
            if self.phase in {"recording", "paused", "saving", "transcribing"}:
                raise RuntimeError("A recording is already in progress.")
            settings = load_settings()
            self._settings = settings
            mode = self.mode
            monitor_id = self.monitor_id
            window_id = self.window_id
            recorder = None
            try:
                recorder = connect_obs(settings, obs_password())
                info = apply_capture(recorder._client, mode, monitor_id, window_id)
                recorder.source = WINDOW if info["mode"] == "window" else SCREEN
                session = RecordingSession(recorder, settings)
                root = session.start(title, language=settings.language)
            except (RecorderError, OSError, ValueError, RuntimeError) as exc:
                if recorder is not None:
                    recorder.close()
                raise RuntimeError(str(exc)) from exc
            self._recorder = recorder
            self._session = session
            self.title = title
            self.folder = str(root)
            self.transcript = ""
            self.snaps = 0
            self.elapsed_s = 0.0
            self.progress = ""
            self.phase = "recording"
            self.obs_ok = True
            self.obs_detail = "Recording."
            self.message, self.detail = status_copy("recording", title, self._hotkey_label())
            if is_zoom_meeting(info["window_id"]):
                self.detail = (
                    f"Press {self._hotkey_label()} for a screenshot. "
                    "If the Zoom window closes, Scribe stops the recording."
                )
                self._watch_zoom_window()
            self._listen()
        return self.view()

    def _listen(self) -> None:
        if self._settings is None:
            return
        try:
            listener = hotkey.HotkeyListener(self._settings.snap_hotkey, self.snap)
            listener.start()
        except (hotkey.HotkeyError, ValueError) as exc:
            self._listener = None
            self.detail = f"Hotkey unavailable ({exc}). Use the Screenshot button."
            return
        self._listener = listener

    def _watch_zoom_window(self) -> None:
        self._zoom_misses = 0
        self._zoom_watch = threading.Event()
        threading.Thread(target=self._zoom_loop, name="scribe-zoom", daemon=True).start()

    def _stop_zoom_watch(self) -> None:
        watch, self._zoom_watch = self._zoom_watch, None
        if watch is not None:
            watch.set()

    def _zoom_loop(self) -> None:
        watch = self._zoom_watch
        while watch is not None and not watch.wait(ZOOM_POLL_S):
            with _LOCK:
                if self.phase not in {"recording", "paused"} or not is_zoom_meeting(self.window_id):
                    return
                present = self._zoom_window_present()
                self._zoom_misses, ended = window_misses(present, self._zoom_misses)
            if ended:
                try:
                    self.stop(reason="zoom")
                except RuntimeError:
                    return
                _notify_webinar_ended()
                return

    def _zoom_window_present(self) -> bool | None:
        """True when a Zoom meeting window is visible. None when the list cannot be read."""
        windows = _enumerate_zoom_windows()
        if windows is None:
            return None
        return zoom_meeting_visible(windows)

    def _unlisten(self) -> None:
        listener, self._listener = self._listener, None
        if listener is not None:
            listener.stop()

    def snap(self) -> dict:
        with _LOCK:
            session = self._session
            if session is None or self.phase not in {"recording", "paused"}:
                raise RuntimeError("Start a recording before taking a screenshot.")
            try:
                bookmark = session.snap()
            except (RecorderError, OSError, ValueError) as exc:
                self.message = str(exc)
                raise RuntimeError(str(exc)) from exc
            self.snaps += 1
            self.detail = f"Saved screenshot {bookmark.index}."
            sound = self.snap_sound
        if sound:
            play_shutter()
        return self.view()

    def set_snap_sound(self, enabled: bool) -> dict:
        settings = update_settings(snap_sound=bool(enabled))
        with _LOCK:
            self.snap_sound = settings.snap_sound
            if self._settings is not None:
                self._settings = replace(self._settings, snap_sound=settings.snap_sound)
        return self.view()

    def pause(self) -> dict:
        with _LOCK:
            session = self._session
            if session is None or self.phase not in {"recording", "paused"}:
                raise RuntimeError("Nothing is recording.")
            try:
                paused = session.toggle_pause()
            except (RecorderError, OSError, ValueError) as exc:
                self.message = str(exc)
                raise RuntimeError(str(exc)) from exc
            self.phase = "paused" if paused else "recording"
            self.message, self.detail = status_copy(self.phase, self.title, self._hotkey_label())
        return self.view()

    def stop(self, reason: str = "") -> dict:
        self._stop_zoom_watch()
        with _LOCK:
            session = self._session
            if session is None or self.phase not in {"recording", "paused"}:
                raise RuntimeError("Nothing is recording.")
            root = session.root
            self.phase = "saving"
            self.progress = ""
            self.message, self.detail = status_copy("saving", self.title, self._hotkey_label())
        self._unlisten()
        with _LOCK:
            try:
                session.stop()
            except (RecorderError, OSError, ValueError) as exc:
                self.phase = "error"
                self.message = str(exc)
                self.detail = ""
                self.progress = ""
                self._release()
                raise RuntimeError(str(exc)) from exc
            self._release()
            self.folder = str(root)
            self.phase = "transcribing"
            self.transcribe_pct = 0
            if reason == "zoom":
                self.message, self.detail = zoom_ended_copy(self.title)
            else:
                self.message, self.detail = status_copy(
                    "transcribing", self.title, self._hotkey_label()
                )
        threading.Thread(
            target=self._transcribe, args=(root,), name="scribe-process", daemon=False
        ).start()
        return self.view()

    def _transcribe(self, root: Path) -> None:
        settings = load_settings()
        try:
            state = load_session(root)
            video = SessionPaths.from_state(root, state).recording_path
            total = media.probe_duration(settings, video)
        except (OSError, ValueError, media.ToolError):
            total = None
        with _LOCK:
            self.transcribe_total_s = total

        def note(line: str) -> None:
            with _LOCK:
                apply_tool_line(self, line)

        try:
            run_pipeline(root, settings, log=note)
        except (PipelineError, OSError, ValueError) as exc:
            with _LOCK:
                self.phase = "error"
                self.message = str(exc)
                self.detail = ""
                self.progress = ""
                self.transcribe_pct = None
            return
        transcript = root / "transcript.md"
        with _LOCK:
            self.phase = "done"
            self.progress = ""
            self.transcribe_pct = None
            self.transcript = str(transcript) if transcript.is_file() else ""
            self.folder = str(root)
            self.message, self.detail = status_copy("done", self.title, self._hotkey_label())

    def _release(self) -> None:
        recorder, self._recorder = self._recorder, None
        self._session = None
        if recorder is not None:
            recorder.close()

    def shutdown(self) -> None:
        self._stop_zoom_watch()
        with _LOCK:
            session = self._session
            active = session is not None and self.phase in {"recording", "paused"}
        self._unlisten()
        with _LOCK:
            if not active:
                self._release()
                return
            try:
                session.stop()
            except Exception as exc:
                log(f"could not stop the recording on exit: {exc}")
            self._release()
            self.phase = "idle"

    def open_folder(self) -> str:
        with _LOCK:
            folder = self.folder
            base = output_base(self._settings or load_settings())
        if not folder:
            raise RuntimeError("No session folder yet.")
        path = Path(folder)
        if not _inside(path, base):
            raise PermissionError("That folder is outside the recordings directory.")
        if not path.is_dir():
            raise FileNotFoundError(folder)
        os.startfile(path)  # noqa: S606 - the user's own session folder
        return str(path)


ENGINE = Engine()


def _enumerate_zoom_windows() -> list[tuple[str, bool, bool, int, int]] | None:
    """Visible and hidden Zoom windows. None when Windows cannot be asked."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found: list[tuple[str, bool, bool, int, int]] = []

    def callback(hwnd, _lparam):
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        name = cls.value
        if "Zoom" not in name and "Conf" not in name and "ZP" not in name:
            return True
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        found.append(
            (
                name,
                bool(user32.IsWindowVisible(hwnd)),
                bool(user32.IsIconic(hwnd)),
                rect.right - rect.left,
                rect.bottom - rect.top,
            )
        )
        return True

    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(callback)
    if not user32.EnumWindows(proc, 0):
        return None
    return found


def _obs_running() -> bool:
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq obs64.exe", "/NH"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "obs64.exe" in out.stdout.lower()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        return

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in {"127.0.0.1", "localhost"}

    def _send(self, code: int, body: bytes, content_type: str, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code: int, data: dict) -> None:
        self._send(code, json.dumps(data).encode("utf-8"), "application/json; charset=utf-8")

    def _error(self, exc: Exception) -> None:
        code = 400
        if isinstance(exc, PermissionError):
            code = 403
        elif isinstance(exc, FileNotFoundError):
            code = 404
        elif not isinstance(exc, (ValueError, RuntimeError)):
            code = 500
            log(traceback.format_exc())
        self._json(code, {"error": str(exc)})

    def do_GET(self) -> None:
        if not self._host_ok():
            return self._json(403, {"error": "bad host"})
        path = urllib.parse.urlsplit(self.path).path
        try:
            if path in {"/", "/index.html"}:
                html = UI_FILE.read_text(encoding="utf-8").replace("__WEBINAR_TOKEN__", TOKEN)
                csp = (
                    "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                    "script-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                    "connect-src 'self'; frame-ancestors 'none'"
                )
                return self._send(
                    200,
                    html.encode("utf-8"),
                    "text/html; charset=utf-8",
                    {"Content-Security-Policy": csp},
                )
            if path == "/api/ping":
                return self._json(200, {"app": "webinar", "ok": True})
            if path == "/api/status":
                ENGINE.check_obs()
                return self._json(200, ENGINE.view())
            return self._json(404, {"error": "not found"})
        except Exception as exc:
            self._error(exc)

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_POST(self) -> None:
        if not self._host_ok():
            return self._json(403, {"error": "bad host"})
        origin = self.headers.get("Origin")
        if origin and urllib.parse.urlsplit(origin).hostname not in {"127.0.0.1", "localhost"}:
            return self._json(403, {"error": "cross-origin request refused"})
        if not secrets.compare_digest(self.headers.get("X-Webinar-Token") or "", TOKEN):
            return self._json(403, {"error": "missing or wrong X-Webinar-Token"})
        length = int(self.headers.get("Content-Length") or 0)
        if length > 100_000:
            return self._json(413, {"error": "request too large"})
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return self._json(400, {"error": "expected JSON"})
        path = urllib.parse.urlsplit(self.path).path
        try:
            if path == "/api/open-obs":
                return self._json(200, {"message": ENGINE.open_obs(), **ENGINE.view()})
            if path == "/api/capture":
                return self._json(
                    200,
                    ENGINE.prepare_capture(
                        str(body.get("mode") or "screen"),
                        str(body.get("monitor_id") or ""),
                        str(body.get("window_id") or ""),
                    ),
                )
            if path == "/api/start":
                return self._json(200, ENGINE.start(str(body.get("title") or "")))
            if path == "/api/snap":
                return self._json(200, ENGINE.snap())
            if path == "/api/sound":
                enabled = body.get("enabled")
                if not isinstance(enabled, bool):
                    raise ValueError("Choose whether the screenshot sound is on.")
                return self._json(200, ENGINE.set_snap_sound(enabled))
            if path == "/api/pause":
                return self._json(200, ENGINE.pause())
            if path == "/api/stop":
                return self._json(200, ENGINE.stop())
            if path == "/api/open-folder":
                return self._json(200, {"message": ENGINE.open_folder(), **ENGINE.view()})
            return self._json(404, {"error": "not found"})
        except Exception as exc:
            self._error(exc)


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _already_running(port: int) -> bool:
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=0.6) as resp:
            return json.loads(resp.read()).get("app") == "webinar"
    except Exception:
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scribe local page.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    if not UI_FILE.is_file():
        log(f"Missing {UI_FILE.name} next to scribe_page.py")
        return 1
    port = args.port
    if not _port_free(port):
        if not args.no_browser and _already_running(port):
            webbrowser.open(f"http://127.0.0.1:{port}/")
            log(f"Scribe is already open at http://127.0.0.1:{port}/")
            return 0
        port = 0
    atexit.register(ENGINE.shutdown)
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    log(f"Scribe: {url}")
    if not args.no_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        ENGINE.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
