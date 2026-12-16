"""Credentials, audio preparation and the transcription job from request to saved transcript."""
import asyncio
import json
import subprocess
from dataclasses import replace
from uuid import uuid4

import pytest

from app.core.credentials import CredentialStore
from app.media import MediaValidationError
from app.providers.base import ProviderError, TranscriptionResult, UploadLimits
from app.providers.openai import OpenAIProvider
from app.services import audio
from app.services.audio import choose_splits, parse_silences, prepare_audio
from test_api import _app
from test_library import client_for
from test_media_files import FFMPEG, PICTURE, TONE, make

LIMITS = OpenAIProvider.limits
KEY = "sk-test-THIS-IS-NOT-A-REAL-KEY-0123456789"
needs_ffmpeg = pytest.mark.skipif(not FFMPEG.is_file(), reason="run scripts/fetch-ffmpeg.ps1 first")


class FakeStore:
    def __init__(self, **secrets):
        self.secrets = secrets

    def set(self, key, secret):
        self.secrets[key] = secret

    def get(self, key):
        return self.secrets.get(key)

    def delete(self, key):
        self.secrets.pop(key, None)

    def exists(self, key):
        return key in self.secrets


class FakeProvider(OpenAIProvider):
    """Real identity and capabilities, scripted answers."""

    def __init__(self, *answers):
        super().__init__()
        self.answers, self.seen = list(answers), []
        self.waiting = asyncio.Event()

    async def transcribe_file(self, secret, request):
        assert request.audio_path.is_file()
        self.seen.append((secret, request))
        answer = self.answers.pop(0)
        if answer == "hang":
            self.waiting.set()
            await asyncio.Event().wait()
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
async def ready(monkeypatch, tmp_path):
    """The app with one imported MP4, a stored key and a scripted provider."""
    main = _app(monkeypatch, tmp_path)
    main.transcription.credentials = FakeStore(openai=KEY)

    async def begin(*answers):
        main.transcription.providers["openai"] = FakeProvider(*answers)
        source = make(tmp_path / "meeting.mp4", *TONE, *PICTURE, "-c:v", "mpeg4")
        client = client_for(main)
        recording_id = (await client.post("/api/v1/recordings/import", json={"path": str(source)})).json()["recording_id"]
        return main, client, recording_id

    yield begin
    await main.transcription.close()
    main.db.close()


async def run(client, recording_id, **extra):
    response = await client.post(f"/api/v1/recordings/{recording_id}/transcribe", json={"provider": "openai", "upload_confirmed": True, **extra})
    assert response.status_code == 202, response.text
    return response.json()["id"]


async def finished(main, client, recording_id):
    while main.transcription._tasks:
        await asyncio.sleep(0.02)
    return (await client.get(f"/api/v1/recordings/{recording_id}")).json()


def test_windows_credential_manager_round_trip():
    store = CredentialStore(f"Trivim test {uuid4()}")
    try:
        assert store.get("openai") is None and not store.exists("openai")
        store.set("openai", KEY)
        assert store.get("openai") == KEY
        store.set("openai", KEY + "2")
        assert store.get("openai") == KEY + "2"
    finally:
        store.delete("openai")
    assert not store.exists("openai")
    store.delete("openai")


async def test_key_is_never_returned_or_written_to_disk(monkeypatch, tmp_path, caplog):
    main = _app(monkeypatch, tmp_path)
    main.transcription.credentials = FakeStore()
    client = client_for(main)
    url = "/api/v1/providers/openai/credentials"
    bodies = [(await client.put(url, json={"api_key": f"  {KEY}\n"})).text]
    assert main.transcription.credentials.get("openai") == KEY
    for bad in ("short", KEY + " two words", KEY + "é"):
        response = await client.put(url, json={"api_key": bad})
        assert response.status_code == 422
        bodies.append(response.text)
    bodies.append((await client.put(url, json={"api_key": [KEY]})).text)
    listed = await client.get("/api/v1/providers")
    bodies += [listed.text, (await client.get("/api/v1/diagnostics")).text]
    assert listed.json()[0]["configured"] is True
    assert (await client.delete(url)).status_code == 204
    assert (await client.get("/api/v1/providers")).json()[0]["configured"] is False
    assert (await client.post("/api/v1/providers/openai/test")).json()["error"]["code"] == "PROVIDER_NOT_CONFIGURED"
    assert (await client.put("/api/v1/providers/unknown/credentials", json={"api_key": KEY})).status_code == 404
    main.db.close()
    assert KEY not in "".join(bodies) + caplog.text
    assert not [f for f in (tmp_path / "Trivim").rglob("*") if f.is_file() and KEY.encode() in f.read_bytes()]


@needs_ffmpeg
async def test_transcript_is_saved_with_its_details(ready):
    main, client, recording_id = await ready(TranscriptionResult("नमस्ते everyone", ["hi", "en"]))
    original = next((main.runtime.data_dir / "media").iterdir())
    before = original.read_bytes()
    await run(client, recording_id, language="hi")
    detail = await finished(main, client, recording_id)
    secret, request = main.transcription.providers["openai"].seen[0]
    assert (secret, request.language, request.audio_path.suffix) == (KEY, "hi", ".mp3")
    assert detail["status"] == "transcribed"
    assert detail["job"]["status"] == "completed" and detail["job"]["error_code"] is None
    transcript = detail["transcript"]
    assert {k: transcript[k] for k in ("recording_id", "provider_key", "model", "text", "language")} == {
        "recording_id": recording_id, "provider_key": "openai", "model": "gpt-transcribe", "text": "नमस्ते everyone", "language": "hi,en"}
    assert transcript["created_at"]
    assert (await client.get(f"/api/v1/transcripts/{transcript['id']}")).json() == transcript
    assert original.read_bytes() == before
    assert list((main.runtime.data_dir / "cache").iterdir()) == []
    log = (main.runtime.data_dir / "logs" / "trivim.log").read_text(encoding="utf-8")
    assert KEY not in log and "नमस्ते" not in log
    assert (await client.delete(f"/api/v1/recordings/{recording_id}")).status_code == 204
    assert (await client.get(f"/api/v1/transcripts/{transcript['id']}")).status_code == 404


@needs_ffmpeg
@pytest.mark.parametrize("answer, code", [
    (ProviderError("PROVIDER_CREDENTIALS_INVALID", "OpenAI rejected the API key."), "PROVIDER_CREDENTIALS_INVALID"),
    (TranscriptionResult("", []), "EMPTY_TRANSCRIPT"),
    (RuntimeError(f"bug mentioning {KEY}"), "INTERNAL_ERROR"),
])
async def test_failure_is_recorded_and_can_be_retried(ready, answer, code):
    main, client, recording_id = await ready(answer, TranscriptionResult("second try"))
    await run(client, recording_id)
    detail = await finished(main, client, recording_id)
    assert (detail["status"], detail["job"]["status"], detail["job"]["error_code"]) == ("transcription_failed", "failed", code)
    assert detail["transcript"] is None and KEY not in json.dumps(detail)
    assert list((main.runtime.data_dir / "cache").iterdir()) == []
    await run(client, recording_id)
    assert (await finished(main, client, recording_id))["transcript"]["text"] == "second try"


@needs_ffmpeg
async def test_failed_rerun_keeps_the_earlier_transcript(ready):
    main, client, recording_id = await ready(TranscriptionResult("keep me"), ProviderError("PROVIDER_TIMEOUT", "Too slow.", True))
    await run(client, recording_id)
    await finished(main, client, recording_id)
    await run(client, recording_id)
    detail = await finished(main, client, recording_id)
    assert (detail["status"], detail["job"]["error_code"], detail["transcript"]["text"]) == ("transcribed", "PROVIDER_TIMEOUT", "keep me")


@needs_ffmpeg
async def test_nothing_is_sent_without_confirmation_or_a_key(ready):
    main, client, recording_id = await ready()
    url = f"/api/v1/recordings/{recording_id}/transcribe"
    for body in ({"provider": "openai"}, {"provider": "openai", "upload_confirmed": False}, {"provider": "openai", "upload_confirmed": True, "language": "Hindi!"}):
        assert (await client.post(url, json=body)).status_code == 422
    main.transcription.credentials.delete("openai")
    response = await client.post(url, json={"provider": "openai", "upload_confirmed": True})
    assert (response.status_code, response.json()["error"]["code"]) == (409, "PROVIDER_NOT_CONFIGURED")
    assert main.transcription.providers["openai"].seen == []
    assert main.db.execute("SELECT COUNT(*) FROM transcription_jobs").fetchone()[0] == 0


@needs_ffmpeg
async def test_active_job_blocks_a_second_one_and_deletion_until_cancelled(ready):
    main, client, recording_id = await ready("hang")
    job_id = await run(client, recording_id)
    await main.transcription.providers["openai"].waiting.wait()
    again = await client.post(f"/api/v1/recordings/{recording_id}/transcribe", json={"provider": "openai", "upload_confirmed": True})
    assert again.json()["error"]["code"] == "TRANSCRIPTION_ACTIVE"
    assert (await client.delete(f"/api/v1/recordings/{recording_id}")).status_code == 409
    assert (await client.get(f"/api/v1/jobs/{job_id}")).json()["status"] == "transcribing"
    assert (await client.post(f"/api/v1/jobs/{job_id}/cancel")).json()["status"] == "cancelled"
    assert (await client.get(f"/api/v1/recordings/{recording_id}")).json()["status"] == "imported"
    assert list((main.runtime.data_dir / "cache").iterdir()) == []


@needs_ffmpeg
async def test_job_cancelled_before_it_starts_is_closed(ready):
    main, client, recording_id = await ready("hang")
    recording = main.recordings_repo.get_recording(main.db, recording_id)
    job_id = main.transcription.start(recording, "openai", None)
    await main.transcription.cancel(job_id)
    assert (await client.get(f"/api/v1/jobs/{job_id}")).json()["status"] == "cancelled"


@needs_ffmpeg
async def test_closing_the_app_marks_the_job_interrupted(ready):
    main, client, recording_id = await ready("hang")
    await run(client, recording_id)
    await main.transcription.providers["openai"].waiting.wait()
    await main.transcription.close()
    job = (await client.get(f"/api/v1/recordings/{recording_id}")).json()["job"]
    assert (job["status"], job["error_code"]) == ("failed", "INTERRUPTED")


async def test_crash_is_recovered_on_the_next_start(monkeypatch, tmp_path):
    main = _app(monkeypatch, tmp_path)
    main.db.execute("INSERT INTO recordings(id,title,source_type,status,created_at,updated_at) VALUES('r','R','file','transcribing','2026','2026')")
    main.db.execute("INSERT INTO transcription_jobs(id,recording_id,provider_key,mode,language_mode,status,created_at) VALUES('j','r','openai','file','auto','transcribing','2026')")
    main.db.commit()
    leftover = main.runtime.data_dir / "cache" / "transcribe-j"
    leftover.mkdir()
    (leftover / "part-0.mp3").write_bytes(b"x")
    main.db.close()
    main = _app(monkeypatch, tmp_path)
    detail = (await client_for(main).get("/api/v1/recordings/r")).json()
    assert (detail["status"], detail["job"]["error_code"]) == ("transcription_failed", "INTERRUPTED")
    assert not leftover.exists()
    main.db.close()


def test_long_audio_is_cut_at_the_longest_nearby_pause():
    minute = 60_000
    assert choose_splits(20 * minute, [], LIMITS) == []
    assert choose_splits(50 * minute, [], LIMITS) == [20 * minute, 40 * minute]
    pauses = [(5 * minute, 5 * minute + 9000), (18 * minute, 18 * minute + 400), (19 * minute, 19 * minute + 2000)]
    assert choose_splits(30 * minute, pauses, LIMITS) == [19 * minute + 1000]
    assert choose_splits(20 * minute + 50, [], LIMITS) == [20 * minute + 50 - 10_000]
    assert parse_silences("silence_start: -0.01\n[x] silence_end: 1.5 | silence_duration: 1.51\n silence_start: 9") == [(-10, 1500)]


@needs_ffmpeg
@pytest.mark.parametrize("name, args, direct", [
    ("a.mp3", TONE, True), ("a.wav", TONE, True), ("a.flac", TONE, True), ("a.ogg", TONE, True), ("a.m4a", TONE, True),
    ("a.aac", TONE, False), ("a.mov", [*TONE, *PICTURE, "-c:v", "mpeg4"], False), ("a.webm", [*TONE, *PICTURE], False),
    ("renamed.mp3", [*TONE, "-f", "wav"], False), ("video.m4a", [*TONE, *PICTURE, "-c:v", "mpeg4", "-f", "mp4"], False),
])
async def test_only_plain_accepted_audio_is_uploaded_as_is(tmp_path, name, args, direct):
    source, work = make(tmp_path / name, *args), tmp_path / "work"
    work.mkdir()
    (part,) = await prepare_audio(source, 2000, work, LIMITS)
    assert (part.path == source) is direct
    if not direct:
        details = subprocess.run([str(FFMPEG.with_name("ffprobe.exe")), "-v", "error", "-show_entries", "stream=codec_name,channels", "-of", "csv=p=0", str(part.path)], capture_output=True, text=True).stdout
        assert details.split() == ["mp3,1"]


@needs_ffmpeg
async def test_long_recording_is_split_and_joined_in_order(ready, monkeypatch, tmp_path):
    limits = UploadLimits(max_bytes=24_000_000, max_part_ms=20_000, split_window_ms=8_000)
    monkeypatch.setattr(OpenAIProvider, "limits", limits)
    monkeypatch.setattr(audio, "SHORTEST_PART_MS", 1_000)
    tone_with_pause = ["-f", "lavfi", "-i", "aevalsrc='if(between(t,15,17),0,0.5*sin(440*2*PI*t))':d=30"]
    work = tmp_path / "work"
    work.mkdir()
    parts = await prepare_audio(make(tmp_path / "long.mp3", *tone_with_pause), 30_000, work, limits)
    assert [p.start_ms for p in parts] == [0, pytest.approx(16_000, abs=200)]
    assert sorted(p.name for p in work.iterdir()) == ["part-0.mp3", "part-1.mp3"]

    main, client, recording_id = await ready(TranscriptionResult("First.", ["en"]), TranscriptionResult("Second.", ["en", "mr"]))
    main.db.execute("UPDATE recordings SET duration_ms = 30000, media_path = ?", (str(tmp_path / "long.mp3"),))
    main.db.commit()
    await run(client, recording_id)
    detail = await finished(main, client, recording_id)
    assert (detail["transcript"]["text"], detail["transcript"]["language"]) == ("First. Second.", "en,mr")
    assert [r.previous_text for _, r in main.transcription.providers["openai"].seen] == ["", "First."]


@needs_ffmpeg
async def test_damaged_or_oversized_audio_is_reported(tmp_path):
    damaged = tmp_path / "bad.aac"
    damaged.write_bytes(b"nothing useful" * 50)
    with pytest.raises(MediaValidationError) as error:
        await prepare_audio(damaged, 1000, tmp_path, LIMITS)
    assert error.value.code == "AUDIO_PREPARATION_FAILED"
    with pytest.raises(MediaValidationError) as error:
        await prepare_audio(make(tmp_path / "a.wav", *TONE), 2000, tmp_path, replace(LIMITS, max_bytes=100))
    assert error.value.code == "AUDIO_TOO_LARGE"
