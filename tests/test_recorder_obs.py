"""OBSRecorder against a fake client. Only the live test touches a real OBS."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from obsws_python.error import OBSSDKError, OBSSDKRequestError, OBSSDKTimeoutError
from websocket import WebSocketConnectionClosedException

from scripts.credentials import obs_password
from scripts.recorder import RecorderError, RecordStatus
from scripts.recorder import obs as obs_mod
from scripts.recorder.obs import OBSRecorder, connect_obs
from scripts.settings import Settings, load_settings

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.errors: dict[str, Exception] = {}
        self.record_status = SimpleNamespace(
            output_active=False, output_paused=False, output_duration=12500, output_bytes=4096
        )
        self.stop_response = SimpleNamespace(output_path="/rec/2026.mkv")
        self.scene = SimpleNamespace(current_program_scene_name="Scene 1")
        self.version = SimpleNamespace(obs_web_socket_version="5.3.4")
        self.record_directory = "C:/Users/me/Videos"
        self.can_pause = True

    def _do(self, name: str, *args: Any) -> None:
        self.calls.append((name, args))
        if name in self.errors:
            raise self.errors[name]

    def get_record_directory(self) -> Any:
        self._do("get_record_directory")
        return SimpleNamespace(record_directory=self.record_directory)

    def set_record_directory(self, directory: str) -> None:
        self._do("set_record_directory", directory)
        self.record_directory = directory

    def start_record(self) -> None:
        self._do("start_record")
        self.record_status.output_active = True

    def pause_record(self) -> None:
        self._do("pause_record")
        if self.can_pause:
            self.record_status.output_paused = True

    def resume_record(self) -> None:
        self._do("resume_record")

    def get_record_status(self) -> Any:
        self._do("get_record_status")
        return self.record_status

    def stop_record(self) -> Any:
        self._do("stop_record")
        self.record_status.output_active = False
        return self.stop_response

    def get_current_program_scene(self) -> Any:
        self._do("get_current_program_scene")
        return self.scene

    def get_version(self) -> Any:
        self._do("get_version")
        return self.version

    def send(self, request: str, payload: dict[str, Any]) -> None:
        self._do("send", request, payload)

    def disconnect(self) -> None:
        self._do("disconnect")


def request_error(code: int, name: str = "Req") -> OBSSDKRequestError:
    return OBSSDKRequestError(name, code, "nope")


@pytest.fixture
def client() -> FakeClient:
    return FakeClient()


def test_start_sets_resolved_directory_then_starts(client: FakeClient, tmp_path: Path) -> None:
    OBSRecorder(client).start(tmp_path / "a" / ".." / "s1")
    names = [c[0] for c in client.calls]
    assert names == [
        "get_record_status",
        "get_record_directory",
        "set_record_directory",
        "start_record",
    ]
    assert client.calls[2][1] == (str((tmp_path / "s1").resolve()),)


def test_start_remembers_users_directory(client: FakeClient, tmp_path: Path) -> None:
    OBSRecorder(client).start(tmp_path / "s1")
    assert (tmp_path / ".obs-record-dir").read_text().strip() == "C:/Users/me/Videos"


def test_after_a_crash_the_users_directory_is_restored(client: FakeClient, tmp_path: Path) -> None:
    # Seen live: a killed `scribe record` leaves OBS saving into the dead session folder.
    (tmp_path / ".obs-record-dir").write_text("C:/Users/me/Videos\n")
    client.record_directory = str(tmp_path / "old-session")
    rec = OBSRecorder(client)
    rec.start(tmp_path / "s2")
    rec.close()
    assert client.record_directory == "C:/Users/me/Videos"
    assert (tmp_path / ".obs-record-dir").read_text().strip() == "C:/Users/me/Videos"


def test_reset_record_directory_after_crash(client: FakeClient, tmp_path: Path) -> None:
    (tmp_path / ".obs-record-dir").write_text("C:/Users/me/Videos\n")
    client.record_directory = str(tmp_path / "old-session")
    OBSRecorder(client).reset_record_directory(tmp_path)
    assert client.record_directory == "C:/Users/me/Videos"


def test_reset_record_directory_leaves_users_choice(client: FakeClient, tmp_path: Path) -> None:
    OBSRecorder(client).reset_record_directory(tmp_path)
    assert "set_record_directory" not in [c[0] for c in client.calls]


def test_start_refuses_when_obs_already_recording(client: FakeClient, tmp_path: Path) -> None:
    client.record_status.output_active = True
    with pytest.raises(RecorderError, match="already recording"):
        OBSRecorder(client).start(tmp_path / "s")
    assert "set_record_directory" not in [c[0] for c in client.calls]


def test_close_restores_users_record_directory(client: FakeClient, tmp_path: Path) -> None:
    rec = OBSRecorder(client)
    rec.start(tmp_path / "s")
    assert client.record_directory != "C:/Users/me/Videos"
    rec.close()
    assert client.record_directory == "C:/Users/me/Videos"


def test_failed_start_restores_record_directory(client: FakeClient, tmp_path: Path) -> None:
    client.errors["start_record"] = request_error(600)
    with pytest.raises(RecorderError):
        OBSRecorder(client).start(tmp_path / "s")
    assert client.record_directory == "C:/Users/me/Videos"


def test_start_when_already_recording(client: FakeClient, tmp_path: Path) -> None:
    client.errors["start_record"] = request_error(500)
    with pytest.raises(RecorderError, match="already recording; stop it in OBS first"):
        OBSRecorder(client).start(tmp_path / "s")


def test_start_other_error_carries_code(client: FakeClient, tmp_path: Path) -> None:
    client.errors["set_record_directory"] = request_error(205)
    with pytest.raises(RecorderError, match="205"):
        OBSRecorder(client).start(tmp_path / "s")


def test_pause_and_resume_map_directly(client: FakeClient) -> None:
    rec = OBSRecorder(client)
    rec.pause()
    rec.resume()
    names = [c[0] for c in client.calls]
    assert names == ["pause_record", "get_record_status", "resume_record"]


def test_pause_that_obs_silently_ignores_is_an_error(client: FakeClient) -> None:
    # Seen live: Simple mode "Same as stream" answers PauseRecord with success but never pauses.
    client.can_pause = False
    t = [0.0]

    def sleep(s: float) -> None:
        t[0] += s

    with pytest.raises(RecorderError, match="Same as stream"):
        OBSRecorder(client, sleep=sleep, clock=lambda: t[0]).pause()


def test_pause_already_paused(client: FakeClient) -> None:
    client.errors["pause_record"] = request_error(502)
    with pytest.raises(RecorderError, match="already paused"):
        OBSRecorder(client).pause()


def test_resume_when_not_paused(client: FakeClient) -> None:
    client.errors["resume_record"] = request_error(503)
    with pytest.raises(RecorderError, match="not paused"):
        OBSRecorder(client).resume()


def test_pause_when_not_recording(client: FakeClient) -> None:
    client.errors["pause_record"] = request_error(501)
    with pytest.raises(RecorderError, match="not recording"):
        OBSRecorder(client).pause()


def test_status_converts_units(client: FakeClient) -> None:
    client.record_status.output_active = True
    client.record_status.output_paused = True
    assert OBSRecorder(client).status() == RecordStatus(
        active=True, paused=True, duration_s=12.5, bytes_written=4096
    )


def test_status_connection_lost(client: FakeClient) -> None:
    client.errors["get_record_status"] = WebSocketConnectionClosedException("gone")
    with pytest.raises(RecorderError, match="OBS"):
        OBSRecorder(client).status()


def test_screenshot_uses_scene_full_resolution(client: FakeClient, tmp_path: Path) -> None:
    target = tmp_path / "slides" / "s1.png"
    OBSRecorder(client).screenshot(target)
    assert target.parent.is_dir()
    request, payload = next(c[1] for c in client.calls if c[0] == "send")
    assert request == "SaveSourceScreenshot"
    assert payload["sourceName"] == "Scene 1"
    assert payload["imageFormat"] == "png"
    assert payload["imageFilePath"] == str(target.resolve())
    assert payload["imageCompressionQuality"] == -1
    # width and height omitted: OBS then keeps the source's full resolution
    assert "imageWidth" not in payload
    assert "imageHeight" not in payload


def test_screenshot_prefers_configured_source(client: FakeClient, tmp_path: Path) -> None:
    OBSRecorder(client, source="Display Capture").screenshot(tmp_path / "a.png")
    payload = next(c[1] for c in client.calls if c[0] == "send")[1]
    assert payload["sourceName"] == "Display Capture"
    assert "get_current_program_scene" not in [c[0] for c in client.calls]


def test_screenshot_error_names_source(client: FakeClient, tmp_path: Path) -> None:
    client.errors["send"] = request_error(600)
    with pytest.raises(RecorderError, match="Display Capture"):
        OBSRecorder(client, source="Display Capture").screenshot(tmp_path / "a.png")


def test_stop_returns_output_path(client: FakeClient) -> None:
    assert OBSRecorder(client).stop() == Path("/rec/2026.mkv")


class StillWriting(FakeClient):
    """OBS reports active for a few polls after StopRecord, and the file keeps growing."""

    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path
        self.stop_response = SimpleNamespace(output_path=str(path))
        self.active_polls = 0

    def stop_record(self) -> Any:
        self._do("stop_record")
        self.active_polls = 3
        return self.stop_response

    def get_record_status(self) -> Any:
        self._do("get_record_status")
        self.record_status.output_active = self.active_polls > 0
        self.active_polls = max(0, self.active_polls - 1)
        return self.record_status


def test_stop_waits_for_obs_to_finish_the_file(tmp_path: Path) -> None:
    video = tmp_path / "out.mkv"
    video.write_bytes(b"x")
    client = StillWriting(video)
    growth = [b"y" * 10, b"y" * 20, b"y" * 20]

    def sleep(_s: float) -> None:
        if not client.record_status.output_active and growth:
            video.write_bytes(growth.pop(0))

    assert OBSRecorder(client, sleep=sleep).stop() == video
    polls = [c[0] for c in client.calls].count("get_record_status")
    assert polls >= 4  # waited out the three "still active" polls
    assert not growth  # and kept waiting until the size stopped changing


def test_stop_gives_up_when_obs_never_finishes(tmp_path: Path) -> None:
    client = StillWriting(tmp_path / "out.mkv")
    client.active_polls = 10**9
    t = [0.0]

    def sleep(s: float) -> None:
        t[0] += s

    client.stop_record = lambda: (client._do("stop_record"), client.stop_response)[1]
    with pytest.raises(RecorderError, match="scribe recover"):
        OBSRecorder(client, sleep=sleep, clock=lambda: t[0]).stop()


def test_malformed_reply_is_a_recorder_error(client: FakeClient) -> None:
    client.errors["get_record_status"] = KeyError("outputActive")
    with pytest.raises(RecorderError, match="unexpected reply"):
        OBSRecorder(client).status()


@pytest.mark.parametrize("value", ["", None])
def test_stop_without_path_fails(client: FakeClient, value: str | None) -> None:
    client.stop_response = SimpleNamespace(output_path=value)
    with pytest.raises(RecorderError, match="output file"):
        OBSRecorder(client).stop()


def test_stop_when_not_recording(client: FakeClient) -> None:
    client.errors["stop_record"] = request_error(501)
    with pytest.raises(RecorderError, match="not recording"):
        OBSRecorder(client).stop()


def test_close_ignores_errors(client: FakeClient) -> None:
    client.errors["disconnect"] = OSError("already closed")
    OBSRecorder(client).close()
    assert [c[0] for c in client.calls] == ["disconnect"]


# connect_obs ----------------------------------------------------------------------------------


def patch_client(monkeypatch: pytest.MonkeyPatch, fake: FakeClient | Exception) -> dict[str, Any]:
    seen: dict[str, Any] = {}

    def factory(**kwargs: Any) -> FakeClient:
        seen.update(kwargs)
        if isinstance(fake, Exception):
            raise fake
        return fake

    monkeypatch.setattr(obs_mod, "ReqClient", factory)
    return seen


def test_connect_builds_client(monkeypatch: pytest.MonkeyPatch, client: FakeClient) -> None:
    seen = patch_client(monkeypatch, client)
    settings = Settings(obs_host="10.0.0.5", obs_port="4466", obs_source="Cam")
    recorder = connect_obs(settings, "pw")
    assert seen == {"host": "10.0.0.5", "port": 4466, "password": "pw", "timeout": 5}
    assert recorder.source == "Cam"


@pytest.mark.parametrize(
    "error",
    [ConnectionRefusedError("x"), TimeoutError("x"), OBSSDKTimeoutError("x")],
)
def test_connect_unreachable(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    patch_client(monkeypatch, error)
    with pytest.raises(RecorderError) as info:
        connect_obs(Settings(obs_host="h", obs_port="1234"), "secret-pw")
    assert "Could not reach OBS at h:1234" in str(info.value)
    assert "Tools > WebSocket Server Settings > Enable WebSocket server." in str(info.value)
    assert "secret-pw" not in str(info.value)


@pytest.mark.parametrize(
    "error",
    [
        OBSSDKError("authentication enabled but no password provided"),
        WebSocketConnectionClosedException("closed by server"),
    ],
)
def test_connect_bad_password(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    patch_client(monkeypatch, error)
    with pytest.raises(RecorderError) as info:
        connect_obs(Settings(), "secret-pw")
    assert "OBS rejected the password" in str(info.value)
    assert "SCRIBE_OBS_PASSWORD" in str(info.value)
    assert "webinar-scribe-obs" in str(info.value)
    assert "secret-pw" not in str(info.value)


def test_connect_bad_port_setting() -> None:
    with pytest.raises(RecorderError, match="obs_port"):
        connect_obs(Settings(obs_port="abc"), "")


def test_connect_old_websocket_version(monkeypatch: pytest.MonkeyPatch, client: FakeClient) -> None:
    client.version = SimpleNamespace(obs_web_socket_version="5.2.3")
    patch_client(monkeypatch, client)
    with pytest.raises(RecorderError, match=r"5\.3"):
        connect_obs(Settings(), "")
    assert [c[0] for c in client.calls][-1] == "disconnect"  # no leaked socket


def test_connect_unreadable_version(monkeypatch: pytest.MonkeyPatch, client: FakeClient) -> None:
    client.version = SimpleNamespace(obs_web_socket_version="weird")
    patch_client(monkeypatch, client)
    with pytest.raises(RecorderError, match="version"):
        connect_obs(Settings(), "")


# live -----------------------------------------------------------------------------------------


@pytest.mark.skipif(os.environ.get("SCRIBE_OBS_LIVE") != "1", reason="set SCRIBE_OBS_LIVE=1")
def test_live_status_and_screenshot(tmp_path: Path) -> None:
    recorder = connect_obs(load_settings(), obs_password())
    try:
        recorder.status()
        target = tmp_path / "live.png"
        recorder.screenshot(target)
        assert target.read_bytes().startswith(PNG_MAGIC)
    finally:
        recorder.close()
