import wave
from io import BytesIO

import pytest

from scripts.scribe_page import (
    PRIORITY_CLASS,
    ZOOM_GONE_POLLS,
    ZOOM_POLL_S,
    Engine,
    apply_tool_line,
    fit_transform,
    is_zoom_meeting,
    play_shutter,
    progress_line,
    shutter_wav,
    status_copy,
    window_misses,
    zoom_ended_copy,
    zoom_meeting_visible,
)


def test_a_hidden_zoom_window_is_not_the_webinar():
    hidden_leftover = ("ConfMultiTabContentWndClass", False, False, 1280, 720)
    home = ("ZPPTMainFrmWndClassEx", True, True, 160, 28)
    assert zoom_meeting_visible([hidden_leftover, home]) is False


def test_a_visible_zoom_meeting_window_keeps_the_recording():
    meeting = ("ConfMultiTabContentWndClass", True, False, 1280, 720)
    assert zoom_meeting_visible([meeting]) is True


def test_only_the_zoom_app_meeting_window_counts_as_a_webinar():
    assert is_zoom_meeting("Zoom Webinar:ConfMultiTabContentWndClass:Zoom.exe")
    assert is_zoom_meeting("Weekly session:ConfMultiTabContentWndClass:Zoom.exe")
    assert not is_zoom_meeting("Zoom Workplace:ZPPTMainFrmWndClassEx:Zoom.exe")
    assert not is_zoom_meeting("Zoom Webinar:Chrome_WidgetWin_1:chrome.exe")


def test_zoom_window_must_be_gone_for_5_seconds():
    assert ZOOM_POLL_S * ZOOM_GONE_POLLS == 5


def test_the_zoom_window_must_stay_gone_before_the_recording_stops():
    misses = 0
    ended = False
    for _ in range(ZOOM_GONE_POLLS - 1):
        misses, ended = window_misses(False, misses)
        assert not ended
    misses, ended = window_misses(False, misses)
    assert ended
    assert misses == ZOOM_GONE_POLLS


def test_a_window_list_glitch_does_not_count_as_the_webinar_ending():
    assert window_misses(None, 5) == (0, False)
    assert window_misses(True, 5) == (0, False)


def test_zoom_end_message_names_the_recording():
    message, detail = zoom_ended_copy("Lesson")
    assert message == 'The Zoom webinar ended, so "Lesson" stopped.'
    assert "transcript" in detail


def test_window_match_stays_on_the_same_window_type():
    assert PRIORITY_CLASS == 0


def test_transcribing_status_names_the_recording_and_when_start_returns():
    message, detail = status_copy("transcribing", "Zoom lesson", "Ctrl+Shift")
    assert message == 'You were recording "Zoom lesson". It is now being transcribed.'
    assert detail == "You can start a new recording once the transcript is done."


def test_progress_line_drops_the_timestamp():
    line = "[00:22:36.390 --> 00:22:43.200] downside reversal"
    assert progress_line(line) == "downside reversal"


def test_progress_bar_follows_the_audio_and_does_not_move_backward():
    engine = Engine()
    engine.transcribe_total_s = 1000
    apply_tool_line(engine, "[00:00:01.000 --> 00:01:40.000] hello there")
    assert engine.transcribe_pct == 10
    assert engine.progress == "hello there"
    apply_tool_line(engine, "whisper_print_progress_callback: progress =  40%")
    assert engine.transcribe_pct == 40
    assert engine.progress == "hello there"
    apply_tool_line(engine, "whisper_print_progress_callback: progress =  35%")
    assert engine.transcribe_pct == 40
    assert engine.view()["transcribe_pct"] == 40


def test_view_keeps_the_explanation_when_a_transcript_line_arrives():
    engine = Engine()
    engine.phase = "transcribing"
    engine.title = "Zoom lesson"
    engine.message, engine.detail = status_copy("transcribing", engine.title, "Ctrl+Shift")
    apply_tool_line(engine, "[00:22:36.390 --> 00:22:43.200] downside reversal")
    view = engine.view()
    assert view["message"] == 'You were recording "Zoom lesson". It is now being transcribed.'
    assert view["detail"] == "You can start a new recording once the transcript is done."
    assert view["progress"] == "downside reversal"


def test_play_shutter_starts_the_click_without_waiting(monkeypatch):
    calls: list[tuple[bytes, int]] = []

    def fake_play(data, flags):
        calls.append((data, flags))

    import winsound

    monkeypatch.setattr(winsound, "PlaySound", fake_play)
    play_shutter()
    data, flags = calls[0]
    assert data.startswith(b"RIFF")
    assert flags & winsound.SND_ASYNC
    assert flags & winsound.SND_MEMORY


def test_shutter_wav_is_a_short_click():
    with wave.open(BytesIO(shutter_wav()), "rb") as clip:
        assert clip.getnchannels() == 1
        assert clip.getframerate() == 22050
        assert clip.getnframes() / clip.getframerate() < 0.1


def test_snap_plays_a_click_after_the_screenshot_is_saved(monkeypatch):
    played: list[str] = []
    monkeypatch.setattr("scripts.scribe_page.play_shutter", lambda: played.append("click"))
    engine = Engine()
    engine.phase = "recording"

    class _Session:
        def snap(self):
            return type("Bookmark", (), {"index": 2})()

    engine._session = _Session()
    engine.snap()
    assert played == ["click"]
    assert engine.detail == "Saved screenshot 2."


def test_snap_stays_quiet_when_the_sound_is_off(monkeypatch):
    played: list[str] = []
    monkeypatch.setattr("scripts.scribe_page.play_shutter", lambda: played.append("click"))
    engine = Engine()
    engine.phase = "recording"
    engine.snap_sound = False

    class _Session:
        def snap(self):
            return type("Bookmark", (), {"index": 4})()

    engine._session = _Session()
    view = engine.snap()
    assert played == []
    assert view["snap_sound"] is False
    assert engine.detail == "Saved screenshot 4."


def test_snap_stays_quiet_when_the_screenshot_fails(monkeypatch):
    played: list[str] = []
    monkeypatch.setattr("scripts.scribe_page.play_shutter", lambda: played.append("click"))
    engine = Engine()
    engine.phase = "recording"

    class _Session:
        def snap(self):
            raise OSError("disk full")

    engine._session = _Session()
    with pytest.raises(RuntimeError):
        engine.snap()
    assert played == []


def test_fit_transform_fills_the_canvas_from_the_origin():
    transform = fit_transform(1920, 1080)
    assert transform["positionX"] == 0.0
    assert transform["positionY"] == 0.0
    assert transform["boundsType"] == "OBS_BOUNDS_SCALE_INNER"
    assert transform["boundsWidth"] == 1920.0
    assert transform["boundsHeight"] == 1080.0
