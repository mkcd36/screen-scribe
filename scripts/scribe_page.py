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
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import traceback
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OBS_EXE = Path(r"C:\Program Files\obs-studio\bin\64bit\obs64.exe")
SCREEN = "Screen"
WINDOW = "Window Capture"
METHOD_WGC = 2  # Modern (WGC): the window itself, even when another app covers it
PRIORITY_EXE = 2  # if the title changes, keep a window from the same app
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from scripts.credentials import obs_password  # noqa: E402
from scripts.pipeline import PipelineError  # noqa: E402
from scripts.pipeline import run as run_pipeline  # noqa: E402
from scripts.recorder import RecorderError, hotkey  # noqa: E402
from scripts.recorder.controller import RecordingSession  # noqa: E402
from scripts.recorder.obs import connect_obs  # noqa: E402
from scripts.settings import load_settings, output_base  # noqa: E402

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
            {"method": METHOD_WGC, "priority": PRIORITY_EXE, "cursor": True},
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
        {"window": chosen, "method": METHOD_WGC, "priority": PRIORITY_EXE, "cursor": True},
        True,
    )
    for item in client.get_scene_item_list(scene).scene_items:
        name = _field(item, "sourceName")
        item_id = _field(item, "sceneItemId")
        if name == WINDOW:
            client.set_scene_item_enabled(scene, item_id, True)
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
        self.message = "Open OBS, then choose the whole screen or one window."
        self.folder = ""
        self.transcript = ""
        self.snaps = 0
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
                "message": self.message,
                "folder": self.folder,
                "transcript": self.transcript,
                "snaps": self.snaps,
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
            if info["mode"] == "window":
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
                apply_capture(recorder._client, mode, monitor_id, window_id)
                session = RecordingSession(recorder, settings)
                root = session.start(title, language=settings.language)
            except (RecorderError, OSError, ValueError, RuntimeError) as exc:
                if recorder is not None:
                    recorder.close()
                raise RuntimeError(str(exc)) from exc
            self._recorder = recorder
            self._session = session
            self.folder = str(root)
            self.transcript = ""
            self.snaps = 0
            self.elapsed_s = 0.0
            self.phase = "recording"
            self.obs_ok = True
            self.obs_detail = "Recording."
            self.message = f"Recording. Press {self._hotkey_label()} for a screenshot."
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
            self.message = f"Hotkey unavailable ({exc}). Use the Screenshot button."
            return
        self._listener = listener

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
            self.message = f"Saved screenshot {bookmark.index}."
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
            self.message = "Paused." if paused else "Resumed."
        return self.view()

    def stop(self) -> dict:
        with _LOCK:
            session = self._session
            if session is None or self.phase not in {"recording", "paused"}:
                raise RuntimeError("Nothing is recording.")
            root = session.root
            self.phase = "saving"
            self.message = "Saving the recording…"
        self._unlisten()
        with _LOCK:
            try:
                session.stop()
            except (RecorderError, OSError, ValueError) as exc:
                self.phase = "error"
                self.message = str(exc)
                self._release()
                raise RuntimeError(str(exc)) from exc
            self._release()
            self.folder = str(root)
            self.phase = "transcribing"
            self.message = "Writing the transcript. Leave this page open."
        threading.Thread(
            target=self._transcribe, args=(root,), name="scribe-process", daemon=False
        ).start()
        return self.view()

    def _transcribe(self, root: Path) -> None:
        settings = load_settings()

        def note(line: str) -> None:
            with _LOCK:
                self.message = line

        try:
            run_pipeline(root, settings, log=note)
        except (PipelineError, OSError, ValueError) as exc:
            with _LOCK:
                self.phase = "error"
                self.message = str(exc)
            return
        transcript = root / "transcript.md"
        with _LOCK:
            self.phase = "done"
            self.transcript = str(transcript) if transcript.is_file() else ""
            self.folder = str(root)
            self.message = "Done. The video, screenshots, and transcript are in the folder."

    def _release(self) -> None:
        recorder, self._recorder = self._recorder, None
        self._session = None
        if recorder is not None:
            recorder.close()

    def shutdown(self) -> None:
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
