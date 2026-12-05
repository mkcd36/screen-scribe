"""OBS Studio recorder over obs-websocket v5 (`obsws-python`).

This is the only module that talks to OBS. `OBSRecorder` takes any ReqClient-like object, so
tests pass a fake; `connect_obs` builds the real client and turns every failure into a
`RecorderError` that says how to fix it. The password never appears in a message.
"""

from __future__ import annotations

import contextlib
import logging
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from obsws_python import ReqClient
from obsws_python.error import OBSSDKError, OBSSDKRequestError, OBSSDKTimeoutError
from websocket import WebSocketConnectionClosedException, WebSocketException

from scripts.credentials import OBS_KEYRING_SERVICE, OBS_PASSWORD_ENV
from scripts.recorder import RecorderError, RecordStatus
from scripts.settings import Settings

CONNECT_TIMEOUT_S = 5
MIN_WEBSOCKET_VERSION = (5, 3)  # SetRecordDirectory needs obs-websocket 5.3

# obs-websocket RequestStatus codes for the record output.
_OUTPUT_RUNNING = 500
_OUTPUT_NOT_RUNNING = 501
_OUTPUT_PAUSED = 502
_OUTPUT_NOT_PAUSED = 503

_NOT_RECORDING = "OBS is not recording."


STOP_TIMEOUT_S = 120  # how long to wait for OBS to finish writing the file after Stop
_POLL_S = 0.5

# obsws-python logs the password in clear at INFO when it connects; never let that through.
logging.getLogger("obsws_python").setLevel(logging.WARNING)


class OBSRecorder:
    def __init__(
        self,
        client: Any,
        *,
        source: str = "",
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self.source = source
        self._sleep = sleep
        self._clock = clock
        self._saved_directory: str | None = None

    def start(self, directory: Path) -> None:
        if self.status().active:
            raise RecorderError("OBS is already recording; stop it in OBS first.")
        saved = self._call("read the record directory", self._client.get_record_directory)
        self._saved_directory = str(getattr(saved, "record_directory", "") or "") or None
        try:
            self._call(
                "start recording",
                lambda: self._client.set_record_directory(str(directory.resolve())),
            )
            self._call(
                "start recording",
                self._client.start_record,
                {_OUTPUT_RUNNING: "OBS is already recording; stop it in OBS first."},
            )
        except RecorderError:
            self._restore_directory()
            raise

    def pause(self) -> None:
        self._call(
            "pause recording",
            self._client.pause_record,
            {
                _OUTPUT_PAUSED: "OBS is already paused.",
                _OUTPUT_NOT_RUNNING: _NOT_RECORDING,
            },
        )

    def resume(self) -> None:
        self._call(
            "resume recording",
            self._client.resume_record,
            {
                _OUTPUT_NOT_PAUSED: "OBS is not paused.",
                _OUTPUT_NOT_RUNNING: _NOT_RECORDING,
            },
        )

    def status(self) -> RecordStatus:
        resp = self._call("read the record status", self._client.get_record_status)
        return RecordStatus(
            active=bool(resp.output_active),
            paused=bool(resp.output_paused),
            duration_s=resp.output_duration / 1000,
            bytes_written=int(resp.output_bytes),
        )

    def screenshot(self, path: Path) -> None:
        source = self.source
        if not source:
            scene = self._call("read the current scene", self._client.get_current_program_scene)
            source = scene.current_program_scene_name
        target = path.resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        # Width and height are left out on purpose: OBS then uses the source's full
        # resolution (the library's own method always sends them, as null when None).
        # Quality -1 is OBS's default; PNG is lossless at every quality, the value only
        # trades file size for write time, and 100 ("uncompressed") would bloat the slides.
        payload = {
            "sourceName": source,
            "imageFormat": "png",
            "imageFilePath": str(target),
            "imageCompressionQuality": -1,
        }
        self._call(
            f"screenshot source '{source}'",
            lambda: self._client.send("SaveSourceScreenshot", payload),
        )

    def stop(self) -> Path:
        resp = self._call(
            "stop recording",
            self._client.stop_record,
            {_OUTPUT_NOT_RUNNING: _NOT_RECORDING},
        )
        output = getattr(resp, "output_path", None)
        if not output:
            raise RecorderError("OBS stopped but did not report the output file path.")
        path = Path(output)
        self._wait_until_written(path)
        return path

    def _wait_until_written(self, path: Path) -> None:
        """StopRecord returns before OBS has flushed the file: wait for the output to go
        inactive, then for the file size to hold still, before anyone moves or remuxes it."""
        deadline = self._clock() + STOP_TIMEOUT_S
        while self.status().active:
            if self._clock() > deadline:
                raise RecorderError(
                    "OBS is still finishing the recording file. Wait a minute, then run "
                    "scribe recover."
                )
            self._sleep(_POLL_S)
        last = -1
        while path.is_file():
            size = path.stat().st_size
            if size == last:
                return
            if self._clock() > deadline:
                raise RecorderError(
                    "The recording file is still growing. Wait a minute, then run scribe recover."
                )
            last = size
            self._sleep(_POLL_S)

    def _restore_directory(self) -> None:
        saved, self._saved_directory = self._saved_directory, None
        if saved:
            with contextlib.suppress(Exception):  # best effort: the user's own OBS setting
                self._client.set_record_directory(saved)

    def close(self) -> None:
        self._restore_directory()
        with contextlib.suppress(Exception):  # closing is best effort
            self._client.disconnect()

    @staticmethod
    def _call[T](action: str, fn: Callable[[], T], known: dict[int, str] | None = None) -> T:
        try:
            return fn()
        except OBSSDKRequestError as exc:
            if known and exc.code in known:
                raise RecorderError(known[exc.code]) from exc
            raise RecorderError(f"OBS could not {action} (code {exc.code}): {exc}") from exc
        except (OBSSDKError, WebSocketException, OSError) as exc:
            raise RecorderError(
                f"Lost contact with OBS while trying to {action}. Check OBS is still running."
            ) from exc
        except (ValueError, KeyError, AttributeError) as exc:  # malformed reply
            raise RecorderError(f"OBS sent an unexpected reply while trying to {action}.") from exc


def connect_obs(settings: Settings, password: str) -> OBSRecorder:
    host = settings.obs_host
    try:
        port = int(settings.obs_port)
    except ValueError:
        raise RecorderError(f"obs_port must be a number, got '{settings.obs_port}'.") from None
    try:
        client = ReqClient(host=host, port=port, password=password, timeout=CONNECT_TIMEOUT_S)
    except (OSError, OBSSDKTimeoutError, WebSocketException) as exc:
        # A server that drops the connection during the handshake is a rejected password.
        if not _is_closed_handshake(exc):
            raise RecorderError(
                f"Could not reach OBS at {host}:{port}. "
                "In OBS: Tools > WebSocket Server Settings > Enable WebSocket server."
            ) from exc
        raise _bad_password() from exc
    except OBSSDKError as exc:
        raise _bad_password() from exc
    except (ValueError, KeyError) as exc:  # malformed handshake reply
        raise RecorderError(f"OBS at {host}:{port} sent an unexpected handshake.") from exc
    recorder = OBSRecorder(client, source=settings.obs_source)
    try:
        _check_version(recorder._call("read the OBS version", client.get_version))
    except RecorderError:
        recorder.close()
        raise
    return recorder


def _is_closed_handshake(exc: Exception) -> bool:
    return isinstance(exc, WebSocketConnectionClosedException)


def _bad_password() -> RecorderError:
    return RecorderError(
        f"OBS rejected the password. Set {OBS_PASSWORD_ENV} or store it in the OS keychain "
        f"(service {OBS_KEYRING_SERVICE})."
    )


def _check_version(version: Any) -> None:
    text = str(getattr(version, "obs_web_socket_version", ""))
    match = re.match(r"(\d+)\.(\d+)", text)
    if not match:
        raise RecorderError(f"Could not read the obs-websocket version from OBS (got '{text}').")
    found = (int(match.group(1)), int(match.group(2)))
    if found < MIN_WEBSOCKET_VERSION:
        needed = ".".join(map(str, MIN_WEBSOCKET_VERSION))
        raise RecorderError(
            f"obs-websocket {text} is too old; version {needed} or newer is needed. "
            "Update OBS Studio."
        )
