"""Recording from fake and real audio devices, live text, recovery and the event stream."""
import asyncio
import json
import subprocess
import sys
import threading
import time
import wave
import winreg
import winsound
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.capture import devices as devices_module
from app.capture import recorder as recorder_module
from app.capture.audio import Resampler, WavWriter, repair_wav, to_stored
from app.capture.devices import AudioDevice, CaptureError, WindowsAudio, choose
from app.capture.recorder import Recorder
from app.providers.base import LiveText, ProviderError
from app.services import live as live_module
from test_api import _app
from test_library import HEADERS, client_for
from test_media_files import FFMPEG
from test_transcription import KEY, FakeProvider, FakeStore

needs_ffmpeg = pytest.mark.skipif(not FFMPEG.is_file(), reason="run scripts/fetch-ffmpeg.ps1 first")
MIC = AudioDevice("Desk microphone", "microphone", True, 1, 1, 16000)
SPEAKERS = AudioDevice("Speakers", "system", True, 2, 2, 48000)


class FakeStream:
    loudness = 8000

    def __init__(self, device, on_audio, plays):
        self.device, self._on_audio, self._plays = device, on_audio, plays
        self.active, self._running, self._thread = True, False, None

    def start(self):
        self._running = True
        self._thread = threading.Thread(target=self._play, daemon=True)
        self._thread.start()

    def _play(self):
        """Deliver 50 ms blocks on time, as a sound card does."""
        frames, due = self.device.sample_rate // 20, time.monotonic()
        while self._running and self.active:
            if self._plays:
                tone = np.resize(np.repeat([self.loudness, -self.loudness], 20 * self.device.channels), frames * self.device.channels)
                self._on_audio(tone.astype("<i2").tobytes())
            due += 0.05
            time.sleep(max(0, due - time.monotonic()))

    def stop(self):
        self._running = False
        self._thread.join()

    def close(self):
        self._running = False

    def is_active(self):
        return self.active


class FakeAudio:
    def __init__(self, *devices, silent=()):
        self.listed, self.silent, self.streams = devices, silent, {}

    def __call__(self):
        return self

    def devices(self):
        return list(self.listed)

    def open(self, device, on_audio):
        stream = self.streams[device.source] = FakeStream(device, on_audio, device.source not in self.silent)
        return stream

    def close(self):
        pass


class Events:
    def __init__(self):
        self.blocks, self.warnings, self.reasons = [], [], []

    def live_audio(self, source, position_ms, pcm):
        self.blocks.append((source, position_ms, len(pcm)))

    def levels(self, levels, elapsed_ms, microphone_problem):
        self.last_levels, self.problem = levels, microphone_problem

    def warning(self, code, message):
        self.warnings.append(code)

    def ended(self, reason):
        self.reasons.append(reason)


def record(tmp_path, audio, sources, live_rate=16000):
    events = Events()
    return Recorder(sources, tmp_path, "r", live_rate, events, audio), events


def test_two_sources_stay_in_step_even_when_one_is_silent(tmp_path):
    subject, events = record(tmp_path, FakeAudio(MIC, SPEAKERS, silent=["system"]), {"microphone": None, "system": None})
    subject.open()
    time.sleep(1.6)
    subject.finish()
    lengths = [track.writer.duration_ms for track in subject.tracks]
    assert max(lengths) - min(lengths) < 60 and lengths[0] == pytest.approx(1600, abs=150)
    with wave.open(str(subject.tracks[1].writer.path)) as file:
        assert (file.getnchannels(), file.getframerate()) == (2, 48000)
        assert set(file.readframes(file.getnframes())) == {0}
    assert events.warnings == [] and subject.gaps == [], "a quiet output is not a fault"
    microphone = [position for source, position, _ in events.blocks if source == "microphone"]
    assert microphone == list(range(0, len(microphone) * 100, 100)) and len(microphone) >= 13
    assert {size for _, _, size in events.blocks} == {3200}


def test_pause_is_left_out_and_noted(tmp_path):
    subject, _ = record(tmp_path, FakeAudio(MIC), {"microphone": None})
    subject.open()
    time.sleep(0.5)
    subject.set_paused(True)
    time.sleep(0.8)
    paused_at = subject.elapsed_ms
    subject.set_paused(False)
    time.sleep(0.5)
    subject.finish()
    assert subject.elapsed_ms == pytest.approx(1000, abs=200)
    assert subject.tracks[0].writer.duration_ms == pytest.approx(subject.elapsed_ms, abs=60)
    (gap,) = subject.gaps
    assert gap["kind"] == "paused" and gap["at_ms"] == paused_at and gap["length_ms"] == pytest.approx(800, abs=200)


def test_many_pauses_do_not_push_the_tracks_apart(tmp_path):
    subject, _ = record(tmp_path, FakeAudio(MIC, SPEAKERS, silent=["system"]), {"microphone": None, "system": None})
    subject.open()
    for paused in (True, False) * 5:
        time.sleep(0.2)
        subject.set_paused(paused)
    time.sleep(0.2)
    subject.finish()
    lengths = [track.writer.duration_ms for track in subject.tracks]
    assert max(lengths) - min(lengths) <= 1 and lengths[0] == pytest.approx(subject.elapsed_ms, abs=2)


def test_unplugged_device_stops_and_keeps_the_audio(tmp_path):
    audio = FakeAudio(MIC)
    subject, events = record(tmp_path, audio, {"microphone": None})
    subject.open()
    time.sleep(0.4)
    audio.streams["microphone"].active = False
    subject.join(timeout=3)
    assert not subject.is_alive() and "disconnected" in events.reasons[0]
    assert repair_wav(subject.tracks[0].writer.path)[0] >= 300


def test_full_disk_and_length_limit_stop_safely(tmp_path, monkeypatch):
    subject, events = record(tmp_path, FakeAudio(MIC), {"microphone": None})
    subject.open()

    def full(_):
        raise OSError(28, "No space left")

    monkeypatch.setattr(subject.tracks[0].writer, "write", full)
    subject.join(timeout=3)
    assert "disk" in events.reasons[0]
    (tmp_path / "r-microphone.capture.wav").unlink()
    monkeypatch.setattr(recorder_module, "MAX_SECONDS", 0.2)
    monkeypatch.setattr(recorder_module, "CHECKPOINT_SECONDS", 0.1)
    subject, events = record(tmp_path, FakeAudio(MIC), {"microphone": None})
    subject.open()
    subject.join(timeout=3)
    assert "longest length" in events.reasons[0]


def test_sleeping_computer_does_not_add_hours_of_silence(tmp_path, monkeypatch):
    offset = 0.0
    events = Events()
    subject = Recorder({"microphone": None}, tmp_path, "r", None, events, FakeAudio(MIC), clock=lambda: time.monotonic() + offset)
    subject.open()
    time.sleep(0.4)
    offset = 3600.0
    time.sleep(0.4)
    subject.finish()
    assert subject.elapsed_ms < 1500 and subject.tracks[0].writer.duration_ms < 1500
    assert events.warnings == ["CAPTURE_SLEPT"]
    assert subject.gaps[0]["length_ms"] == pytest.approx(3_600_000, abs=1000)


def test_missing_devices_are_explained(tmp_path):
    for audio, wanted in ((FakeAudio(SPEAKERS), None), (FakeAudio(MIC), "Headset")):
        subject, _ = record(tmp_path, audio, {"microphone": wanted})
        with pytest.raises(CaptureError) as error:
            subject.open()
        assert error.value.code == "CAPTURE_DEVICE_MISSING"
    assert list(tmp_path.iterdir()) == []


def test_choice_follows_windows_and_never_mixes_up_the_sources():
    usb, headset = replace(MIC, id="USB microphone", is_default=False), replace(MIC, id="Bluetooth headset", is_default=True)
    devices = [replace(SPEAKERS, id="USB microphone"), usb, headset]
    assert choose(devices, "microphone", None) == headset
    assert choose(devices, "microphone", "USB microphone") == usb, "an output with the same name is not a microphone"
    assert choose([usb], "microphone", None) == usb, "without a Windows default the first one is used"


def test_listing_tells_microphones_from_loopback_copies(monkeypatch):
    """PortAudio's answers on an imagined laptop. No real device is involved."""
    def entry(index, name, inputs, rate, **extra):
        return {"index": index, "name": name, "hostApi": 2, "maxInputChannels": inputs, "defaultSampleRate": rate, **extra}

    listed = [
        {**entry(0, "Microphone Array", 4, 44100.0), "hostApi": 0}, entry(1, "Speakers", 0, 48000.0),
        entry(2, "Microphone Array", 4, 48000.0), entry(3, "Headset", 1, 16000.0), entry(4, "Speakers [Loopback]", 2, 48000.0, isLoopbackDevice=True)]

    class PortAudio:
        def get_host_api_info_by_type(self, _):
            return {"index": 2, "defaultInputDevice": 3, "defaultOutputDevice": 1}

        def get_device_count(self):
            return len(listed)

        def get_device_info_by_index(self, index):
            return listed[index]

        def open(self, **_):
            raise OSError(-9999, "Unanticipated host error")

    monkeypatch.setattr(devices_module.pyaudio, "PyAudio", PortAudio)
    audio = WindowsAudio()
    assert audio.devices() == [
        AudioDevice("Microphone Array", "microphone", False, 2, 4, 48000), AudioDevice("Headset", "microphone", True, 3, 1, 16000),
        AudioDevice("Speakers", "system", True, 4, 2, 48000)]
    for blocked, code, words in ((True, "MICROPHONE_BLOCKED", "Let desktop apps access"), (False, "CAPTURE_DEVICE_FAILED", "Another program")):
        monkeypatch.setattr(devices_module, "microphone_blocked", lambda blocked=blocked: blocked)
        with pytest.raises(CaptureError) as error:
            audio.open(audio.devices()[1], lambda _: None)
        assert error.value.code == code and words in error.value.message


def test_wasapi_chooses_callback_buffer_size(monkeypatch):
    opened = {}

    class PortAudio:
        def open(self, **options):
            opened.update(options)
            return object()

        def terminate(self):
            pass

    monkeypatch.setattr(devices_module.pyaudio, "PyAudio", PortAudio)
    audio = WindowsAudio()
    stream = audio.open(MIC, lambda _: None)
    assert stream.device == MIC
    assert opened["frames_per_buffer"] == 0


def test_windows_permission_is_read_from_every_switch(monkeypatch):
    values = {}

    def open_key(root, path):
        if (root, path) not in values:
            raise FileNotFoundError
        return nullcontext(values[root, path])

    monkeypatch.setattr(devices_module.winreg, "OpenKey", open_key)
    monkeypatch.setattr(devices_module.winreg, "QueryValueEx", lambda value, _: (value, 1))
    path = devices_module.MICROPHONE_CONSENT
    assert devices_module.microphone_blocked() is False
    for place in ((winreg.HKEY_LOCAL_MACHINE, path), (winreg.HKEY_CURRENT_USER, path), (winreg.HKEY_CURRENT_USER, path + r"\NonPackaged")):
        values[place] = "Deny"
        assert devices_module.microphone_blocked() is True
        values[place] = "Allow"
        assert devices_module.microphone_blocked() is False


def test_silent_microphone_is_reported_while_recording_and_speech_clears_it(tmp_path, monkeypatch):
    monkeypatch.setattr(recorder_module, "MICROPHONE_SILENT_SECONDS", 0.4)
    monkeypatch.setattr(FakeStream, "loudness", 2)  # What a socket without a signal delivered on the development computer.
    subject, events = record(tmp_path, FakeAudio(MIC), {"microphone": None})
    subject.open()
    time.sleep(0.9)
    assert "Desk microphone" in events.problem and "headset with one plug" in events.problem and subject.silent_devices == [MIC]
    monkeypatch.setattr(FakeStream, "loudness", 300)  # Quiet speech, about -41 dB.
    time.sleep(0.5)
    assert events.problem is None and subject.silent_devices == []
    subject.finish()


@pytest.mark.parametrize("device", [MIC, replace(MIC, channels=2, sample_rate=48000), replace(MIC, channels=4, sample_rate=44100)])
def test_microphones_of_any_format_reach_the_file_and_the_live_text(tmp_path, device):
    subject, events = record(tmp_path, FakeAudio(device), {"microphone": None})
    subject.open()
    time.sleep(0.6)
    subject.finish()
    assert subject.silent_devices == [] and events.last_levels["microphone"] > 0.2
    assert {size for _, _, size in events.blocks} == {3200}, "100 ms at 16 kHz whatever the microphone uses"
    with wave.open(str(subject.tracks[0].writer.path)) as file:
        assert file.getframerate() == device.sample_rate and np.frombuffer(file.readframes(1000), "<i2").max() == 8000


def test_interrupted_file_is_repaired(tmp_path):
    writer = WavWriter(tmp_path / "a.wav", 16000, 1)
    writer.write(b"\1\0" * 16000)
    writer._file.write(b"\1")  # Power was lost in the middle of a sample.
    writer._file.close()
    assert repair_wav(writer.path) == (1000, 16000, 1)
    with wave.open(str(writer.path)) as file:
        assert file.getnframes() == 16000
    writer.path.write_bytes(b"RIFF")
    assert repair_wav(writer.path) is None


@pytest.mark.parametrize("source, target", [(48000, 16000), (44100, 16000), (48000, 24000), (16000, 24000)])
def test_resampling_keeps_speech_and_length_across_blocks(source, target):
    t = np.arange(source * 2) / source
    tone = (10000 * np.sin(2 * np.pi * 1000 * t)).astype(np.float32)
    resampler = Resampler(source, target)
    out = np.concatenate([resampler.process(tone[i:i + 2205]) for i in range(0, len(tone), 2205)])
    spectrum = np.abs(np.fft.rfft(out * np.hanning(len(out))))
    assert abs(len(out) - target * 2) <= 1
    assert spectrum.argmax() * target / len(out) == pytest.approx(1000, abs=1)
    assert abs(out[500:-500]).max() == pytest.approx(10000, rel=0.03)
    hiss = (10000 * np.sin(2 * np.pi * 0.49 * source * t)).astype(np.float32)
    if source > target:
        assert abs(Resampler(source, target).process(hiss)[200:]).max() < 100, "sound above the new limit must not fold back"


def test_surround_is_reduced_to_one_channel():
    assert np.frombuffer(to_stored(np.array([[100, 200, 300, 400]], "<i2").tobytes(), 4), "<i2").tolist() == [250]


# The service


class FakeSession:
    """Interim text for each block, and one final text at the end."""

    def __init__(self, provider):
        self.provider, self.queue, self.blocks = provider, asyncio.Queue(), 0

    async def send_audio(self, pcm):
        assert len(pcm) == 4800
        self.blocks += 1
        if self.provider.drop_after == self.blocks:
            self.provider.drop_after = None
            self.queue.put_nowait(ProviderError("PROVIDER_CONNECTION_LOST", "Dropped.", True))
        self.queue.put_nowait(LiveText(f"interim {self.blocks}", False, 0, self.blocks * 100))

    async def keep_alive(self):
        pass

    async def finish(self):
        self.queue.put_nowait(LiveText(f"Final of {self.blocks}.", True, 0, self.blocks * 100))
        self.queue.put_nowait(None)

    async def events(self):
        while (item := await self.queue.get()) is not None:
            if isinstance(item, Exception):
                raise item
            yield item

    async def close(self):
        pass


class LiveProvider(FakeProvider):
    def __init__(self, *failures, drop_after=None):
        super().__init__()
        self.failures, self.drop_after, self.opened = list(failures), drop_after, 0

    async def open_stream(self, secret, language, diarize=False):
        assert secret == KEY
        self.opened += 1
        self.diarize = diarize
        if self.failures:
            raise self.failures.pop(0)
        return FakeSession(self)


@pytest.fixture
async def studio(monkeypatch, tmp_path):
    main = _app(monkeypatch, tmp_path)
    main.transcription.credentials = FakeStore(openai=KEY)
    main.transcription.providers["openai"] = LiveProvider()
    main.capture.audio_system = FakeAudio(MIC, SPEAKERS)
    monkeypatch.setattr(live_module, "RETRY_WAITS", (0.05,) * 8)
    yield main, client_for(main)
    await main.capture.close()
    main.db.close()


LIVE = {"provider": "openai", "upload_confirmed": True}


async def capture_for(client, seconds, mode="microphone", **extra):
    started = await client.post("/api/v1/capture/start", json={"mode": mode, **extra})
    assert started.status_code == 201, started.text
    recording_id = started.json()["recording_id"]
    await asyncio.sleep(seconds)
    stopped = await client.post(f"/api/v1/capture/{recording_id}/stop")
    assert stopped.status_code == 200, stopped.text
    return (await client.get(f"/api/v1/recordings/{recording_id}")).json()


@needs_ffmpeg
async def test_combined_capture_keeps_both_tracks_and_their_text(studio):
    main, client = studio
    detail = await capture_for(client, 1.0, "combined", **LIVE)
    assert (detail["status"], detail["source_type"], detail["job"]["status"], detail["job"]["mode"]) == ("transcribed", "combined", "completed", "stream")
    assert [(t["source_type"], t["channels"], t["codec"]) for t in detail["tracks"]] == [("microphone", 1, "flac"), ("mixed", 1, "flac"), ("system", 2, "flac")]
    assert detail["media_path"].endswith("-mixed.flac") and detail["media_available"]
    assert detail["metadata"]["devices"] == {"microphone": "Desk microphone", "system": "Speakers"}
    assert sorted(s["source"] for s in detail["transcript"]["segments"]) == ["microphone", "system"]
    assert main.transcription.providers["openai"].opened == 2
    assert not list((main.runtime.data_dir / "media").glob("*.wav"))
    out = subprocess.run([str(FFMPEG.with_name("ffprobe.exe")), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", detail["media_path"]], capture_output=True, text=True).stdout
    assert float(out) * 1000 == pytest.approx(detail["duration_ms"], abs=60)
    assert (await client.delete(f"/api/v1/recordings/{detail['id']}")).status_code == 204
    assert list((main.runtime.data_dir / "media").iterdir()) == []


@needs_ffmpeg
async def test_recording_works_without_a_provider(studio):
    _, client = studio
    detail = await capture_for(client, 0.5, "system")
    assert (detail["status"], detail["job"], detail["transcript"]) == ("recorded", None, None)
    assert detail["duration_ms"] == pytest.approx(500, abs=200)


async def test_microphone_test_reports_what_it_hears_and_keeps_nothing(studio, monkeypatch):
    main, client = studio
    url = "/api/v1/microphone-test"
    started = await client.post(url, json={})
    assert started.status_code == 201 and started.json()["device"] == "Desk microphone"
    await asyncio.sleep(0.5)
    report = (await client.get(url)).json()
    assert report["running"] and report["heard"] and report["level"] > 0.2 and report["problem"] is None
    ended = (await client.delete(url)).json()
    assert not ended["running"] and ended["heard"] and ended["captured_ms"] >= 300
    assert (await client.get(url)).json()["error"]["code"] == "MICROPHONE_TEST_ENDED"
    assert (await client.delete(url)).status_code == 409
    assert (await client.get("/api/v1/recordings")).json() == [] and list((main.runtime.data_dir / "media").iterdir()) == []

    monkeypatch.setattr(FakeStream, "loudness", 2)
    await client.post(url, json={})
    await asyncio.sleep(0.3)
    ended = (await client.delete(url)).json()
    assert not ended["heard"] and ended["captured_ms"] >= 100 and "Desk microphone" in ended["problem"]

    await client.post(url, json={})
    main.capture.audio_system.streams["microphone"].active = False
    await asyncio.sleep(0.3)
    report = (await client.get(url)).json()
    assert not report["running"] and "stopped sending audio" in report["problem"]
    assert (await client.post(url, json={"microphone": "Gone"})).json()["error"]["code"] == "CAPTURE_DEVICE_MISSING"


async def test_recording_takes_over_from_a_microphone_test(studio):
    main, client = studio
    await client.post("/api/v1/microphone-test", json={})
    test = main.capture._test
    assert (await client.post("/api/v1/capture/start", json={"mode": "microphone"})).status_code == 201
    assert not test.is_alive()
    assert (await client.post("/api/v1/microphone-test", json={})).json()["error"]["code"] == "CAPTURE_ACTIVE"


@needs_ffmpeg
async def test_a_silent_recording_is_kept_but_never_passed_off_as_good(studio, monkeypatch):
    main, client = studio
    assert "warnings" not in (await capture_for(client, 0.6, "combined"))["metadata"]
    main.capture.audio_system.silent = ["system"]
    assert "warnings" not in (await capture_for(client, 0.6, "combined"))["metadata"], "a computer that plays nothing is ordinary"
    assert "No sound was playing through Speakers" in (await capture_for(client, 0.6, "system"))["metadata"]["warnings"][0]
    monkeypatch.setattr(FakeStream, "loudness", 2)
    for mode in ("microphone", "combined"):
        detail = await capture_for(client, 0.6, mode)
        (warning,) = detail["metadata"]["warnings"]
        assert warning.startswith("This recording has no sound from the microphone.") and detail["media_available"]


@needs_ffmpeg
async def test_dropped_connection_resumes_and_loses_no_words(studio):
    main, client = studio
    provider = main.transcription.providers["openai"] = LiveProvider(drop_after=3)
    detail = await capture_for(client, 1.2, **LIVE)
    assert provider.opened == 2 and detail["job"]["status"] == "completed"
    (segment,) = detail["transcript"]["segments"]
    assert segment["start_ms"] >= 200, "times follow the recording, not the new connection"
    assert any("Reconnecting" in warning for warning in detail["metadata"]["warnings"])


class TwoVoices(FakeSession):
    """Every connection numbers its speakers from 1, as Deepgram does."""

    async def send_audio(self, pcm):
        self.blocks += 1
        if self.blocks == 2:
            self.queue.put_nowait(LiveText("Ready?", True, 0, 100, "1"))
            self.queue.put_nowait(LiveText("Yes.", True, 100, 200, "2"))
            self.queue.put_nowait(LiveText("Good.", True, 200, 300, "1"))
            if self.provider.drop_after:
                self.provider.drop_after = None
                self.queue.put_nowait(ProviderError("PROVIDER_CONNECTION_LOST", "Dropped.", True))

    async def finish(self):
        self.queue.put_nowait(None)


def labelling_provider(main, monkeypatch, **options):
    provider = main.transcription.providers["openai"] = LiveProvider(**options)
    provider.capabilities = replace(provider.capabilities, live_diarization=True)
    monkeypatch.setitem(globals(), "FakeSession", TwoVoices)
    return provider


@needs_ffmpeg
async def test_live_speakers_are_saved_and_survive_edits_restores_and_exports(studio, monkeypatch, tmp_path):
    main, client = studio
    provider = labelling_provider(main, monkeypatch)
    detail = await capture_for(client, 0.6, "system", diarize=True, **LIVE)
    transcript = detail["transcript"]
    assert provider.diarize is True
    assert [(s["speaker"], s["text"]) for s in transcript["segments"]] == [("Speaker 1", "Ready?"), ("Speaker 2", "Yes."), ("Speaker 1", "Good.")]
    assert [tuple(row) for row in main.db.execute("SELECT provider_speaker_ref,display_name FROM speakers ORDER BY display_name")] == [
        ("system:1:1", "Speaker 1"), ("system:1:2", "Speaker 2")]
    url = f"/api/v1/transcripts/{transcript['id']}"
    edits = [{"id": s["id"], "text": s["text"]} for s in transcript["segments"]]
    edits[1]["text"] = "Yes, I am."
    saved = (await client.put(url, json={"revision": 1, "segments": edits})).json()
    assert [(s["speaker"], s["text"]) for s in saved["segments"]][1] == ("Speaker 2", "Yes, I am.")
    path = tmp_path / "a.txt"
    assert (await client.post(f"{url}/export", json={"format": "txt", "path": str(path)})).status_code == 200
    assert "Speaker 1\r\nReady?\r\n\r\nSpeaker 2\r\nYes, I am.\r\n\r\nSpeaker 1\r\nGood." in path.read_bytes().decode("utf-8-sig")
    restored = (await client.post(f"{url}/restore", json={"revision": 2, "restore": 1})).json()
    assert [s["speaker"] for s in restored["segments"]] == ["Speaker 1", "Speaker 2", "Speaker 1"]


@needs_ffmpeg
async def test_speakers_of_two_sources_or_connections_are_never_merged(studio, monkeypatch):
    main, client = studio
    labelling_provider(main, monkeypatch)
    detail = await capture_for(client, 0.6, "combined", diarize=True, **LIVE)
    assert {s["speaker"] for s in detail["transcript"]["segments"]} == {
        "Microphone, speaker 1", "Microphone, speaker 2", "System audio, speaker 1", "System audio, speaker 2"}
    assert all(s["speaker"].startswith({"microphone": "Microphone", "system": "System audio"}[s["source"]]) for s in detail["transcript"]["segments"])
    labelling_provider(main, monkeypatch, drop_after=1)
    detail = await capture_for(client, 1.2, diarize=True, **LIVE)
    assert [s["speaker"] for s in detail["transcript"]["segments"]] == ["Speaker 1", "Speaker 2", "Speaker 1", "Speaker 3", "Speaker 4", "Speaker 3"]
    assert any("numbered afresh" in warning for warning in detail["metadata"]["warnings"])


@needs_ffmpeg
async def test_refused_key_ends_live_text_but_not_the_recording(studio):
    main, client = studio
    main.transcription.providers["openai"] = LiveProvider(ProviderError("PROVIDER_CREDENTIALS_INVALID", "OpenAI rejected the API key."))
    detail = await capture_for(client, 0.6, **LIVE)
    assert (detail["status"], detail["job"]["error_code"], detail["transcript"]) == ("transcription_failed", "PROVIDER_CREDENTIALS_INVALID", None)
    assert detail["media_available"] and detail["duration_ms"] >= 400


async def test_start_is_refused_when_it_should_be(studio):
    main, client = studio

    async def refusal(**body):
        response = await client.post("/api/v1/capture/start", json=body)
        return response.status_code, response.json()["error"]["code"]

    assert await refusal(mode="microphone", provider="openai") == (422, "INVALID_REQUEST")
    assert await refusal(mode="microphone", provider="sarvam", upload_confirmed=True) == (422, "PROVIDER_NO_LIVE")
    assert await refusal(mode="microphone", provider="deepgram", upload_confirmed=True) == (409, "PROVIDER_NOT_CONFIGURED")
    assert await refusal(mode="microphone", provider="openai", upload_confirmed=True, diarize=True) == (422, "PROVIDER_NO_SPEAKERS")
    assert await refusal(mode="microphone", diarize=True) == (422, "PROVIDER_NO_SPEAKERS")
    assert await refusal(mode="microphone", microphone="Gone") == (409, "CAPTURE_DEVICE_MISSING")
    assert (await client.get("/api/v1/recordings")).json() == []
    started = (await client.post("/api/v1/capture/start", json={"mode": "microphone"})).json()
    assert await refusal(mode="system") == (409, "CAPTURE_ACTIVE")
    assert (await client.delete(f"/api/v1/recordings/{started['recording_id']}")).json()["error"]["code"] == "CAPTURE_ACTIVE"
    assert (await client.get("/api/v1/capture")).json()["recording_id"] == started["recording_id"]
    assert (await client.post(f"/api/v1/capture/{started['recording_id']}/pause")).json()["paused"] is True
    assert (await client.post(f"/api/v1/capture/{started['recording_id']}/resume")).json()["paused"] is False
    assert (await client.post("/api/v1/capture/other/stop")).json()["error"]["code"] == "CAPTURE_NOT_ACTIVE"


@needs_ffmpeg
async def test_crash_during_capture_is_recovered(monkeypatch, tmp_path):
    main = _app(monkeypatch, tmp_path)
    main.transcription.credentials = FakeStore(openai=KEY)
    main.transcription.providers["openai"] = LiveProvider()
    main.capture.audio_system = FakeAudio(MIC, SPEAKERS)
    client = client_for(main)
    started = (await client.post("/api/v1/capture/start", json={"mode": "combined", **LIVE})).json()
    await asyncio.sleep(0.6)
    capture = main.capture.current
    main.capture._on_text("microphone", LiveText("Said before the crash.", True, 0, 500))
    # Stand in for a crash: the threads end, and nothing that follows a normal stop happens.
    for transcriber in capture.transcribers.values():
        await transcriber.cancel()
    await asyncio.to_thread(capture.recorder.finish)
    main.capture.current = None
    main.db.close()

    main = _app(monkeypatch, tmp_path)
    await main.capture.recover()
    detail = (await client_for(main).get(f"/api/v1/recordings/{started['recording_id']}")).json()
    assert (detail["status"], detail["job"]["error_code"]) == ("transcribed", "INTERRUPTED")
    assert detail["transcript"]["text"] == "Said before the crash."
    assert len(detail["tracks"]) == 3 and detail["duration_ms"] >= 400 and "recovered" in detail["metadata"]["stopped_early"]
    assert not list((main.runtime.data_dir / "media").glob("*.wav"))
    main.db.close()


@needs_ffmpeg
def test_event_stream_needs_the_token_and_reports_the_recording(monkeypatch, tmp_path):
    main = _app(monkeypatch, tmp_path)
    main.transcription.credentials = FakeStore(openai=KEY)
    main.transcription.providers["openai"] = LiveProvider()
    main.capture.audio_system = FakeAudio(MIC)
    origin = {"origin": "http://127.0.0.1:1420"}
    with TestClient(main.app, headers=HEADERS) as client:
        recording_id = client.post("/api/v1/capture/start", json={"mode": "microphone", **LIVE}).json()["recording_id"]
        url = f"/api/v1/capture/{recording_id}/events"
        with pytest.raises(WebSocketDisconnect), client.websocket_connect(url, headers={"origin": "https://evil.example"}):
            pass
        with client.websocket_connect(url, headers=origin) as socket:
            socket.send_text("wrong")
            with pytest.raises(WebSocketDisconnect):
                socket.receive_text()
        with client.websocket_connect(url, headers=origin) as socket:
            socket.send_text(HEADERS["X-Trivim-Token"])
            events = [json.loads(socket.receive_text())]
            while not {"transcript.partial", "audio.level"} <= {e["type"] for e in events}:
                events.append(json.loads(socket.receive_text()))
            client.post(f"/api/v1/capture/{recording_id}/stop")
            while events[-1]["type"] != "capture.stopped":
                events.append(json.loads(socket.receive_text()))
    assert events[0]["type"] == "capture.started" and events[0]["title"].startswith("Microphone recording")
    assert "transcript.segment_final" in {e["type"] for e in events}
    assert all(e["recording_id"] == recording_id and e["timestamp"] for e in events)
    numbers = [e["event_id"] for e in events]
    assert numbers == sorted(numbers)
    assert KEY not in json.dumps(events)


# Real hardware


def real_output():
    try:
        system = WindowsAudio()
    except Exception:
        return False
    try:
        return any(device.source == "system" for device in system.devices())
    finally:
        system.close()


@pytest.mark.skipif(not real_output(), reason="this computer has no sound output")
def test_real_system_audio_is_heard(tmp_path):
    """Plays two short tones and records them through WASAPI loopback."""
    subject, events = record(tmp_path, WindowsAudio, {"system": None})
    subject.open()
    time.sleep(0.3)
    winsound.Beep(1000, 600)
    subject.finish()
    with wave.open(str(subject.tracks[0].writer.path)) as file:
        samples = np.frombuffer(file.readframes(file.getnframes()), "<i2")[:: file.getnchannels()].astype(float)
        rate = file.getframerate()
    assert events.reasons == [None]
    assert len(samples) / rate == pytest.approx(subject.elapsed_ms / 1000, abs=0.1)
    if abs(samples).max() < 50:
        pytest.skip("the output is muted, so there is nothing to hear")
    spectrum = np.abs(np.fft.rfft(samples * np.hanning(len(samples))))
    assert spectrum.argmax() * rate / len(samples) == pytest.approx(1000, abs=15)


def test_listing_devices_from_several_threads_does_not_crash_the_process():
    """PortAudio is not thread-safe, and the crash takes the whole process with it, so a separate one runs this."""
    script = (
        "from concurrent.futures import ThreadPoolExecutor\n"
        "from app.capture.devices import WindowsAudio\n"
        "def once(_):\n"
        "    audio = WindowsAudio(); audio.devices(); audio.close()\n"
        "with ThreadPoolExecutor(4) as pool: list(pool.map(once, range(24)))\n"
    )
    result = subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).parents[1], capture_output=True, timeout=120)
    assert result.returncode == 0, result.stderr.decode(errors="replace")[-500:]
