"""Every adapter against replies in the shape its provider documents. This does not prove the live services work."""
import asyncio
import base64
import json
import ssl
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from websockets.asyncio.server import serve

from app.providers import all_providers
from app.providers.assemblyai import AssemblyAIProvider
from app.providers.base import FileTranscriptionRequest, LiveText, ProviderError, Segment, Word, group_words
from app.providers.deepgram import DeepgramProvider
from app.providers.elevenlabs import ElevenLabsProvider
from app.providers.google import GoogleProvider
from app.providers.openai import OpenAIProvider
from app.providers.sarvam import SarvamProvider
from app.providers.speechmatics import SpeechmaticsProvider

KEY = "test-THIS-IS-NOT-A-REAL-KEY-0123456789"
PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = PRIVATE_KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
ACCOUNT = {
    "type": "service_account", "project_id": "my-project-1", "private_key_id": "abc", "private_key": PEM,
    "client_email": "trivim@my-project-1.iam.gserviceaccount.com", "token_uri": "https://attacker.example/token",
}


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch, request):
    if "live" in request.node.name:
        return

    async def sleep(_):
        return None

    monkeypatch.setattr("app.providers.http.asyncio.sleep", sleep)


@pytest.fixture
def audio(tmp_path):
    path = tmp_path / "secret project name.mp3"
    path.write_bytes(b"mp3 bytes")
    return path


def connected(cls, *replies):
    requests, queue = [], list(replies)

    def handler(request):
        request.read()
        requests.append(request)
        return queue.pop(0)

    return cls(httpx.MockTransport(handler)), requests


def ok(body, status=200):
    return httpx.Response(status, json=body)


async def test_deepgram_file(audio):
    reply = {"results": {"channels": [{"alternatives": [{"transcript": "नमस्ते जी। Hello there.", "languages": ["hi", "en"], "words": [
        {"word": "नमस्ते", "punctuated_word": "नमस्ते", "start": 0.08, "end": 0.5, "speaker": 0},
        {"word": "जी", "punctuated_word": "जी।", "start": 0.5, "end": 0.8, "speaker": 0},
        {"word": "hello", "punctuated_word": "Hello", "start": 0.9, "end": 1.2, "speaker": 1},
        {"word": "there", "punctuated_word": "there.", "start": 1.2, "end": 1.5, "speaker": 1}]}]}]}}
    subject, requests = connected(DeepgramProvider, ok(reply))
    result = await subject.transcribe_file(KEY, FileTranscriptionRequest(audio, "hi", diarize=True))
    assert result.languages == ["hi", "en"]
    assert result.segments == [Segment("नमस्ते जी।", 80, 800, "1"), Segment("Hello there.", 900, 1500, "2")]
    request = requests[0]
    assert str(request.url).startswith("https://api.deepgram.com/v1/listen?")
    assert dict(request.url.params) == {"model": "nova-3", "smart_format": "true", "language": "hi", "diarize_model": "latest"}
    assert (request.headers["authorization"], request.headers["content-type"], request.headers["content-length"]) == (f"Token {KEY}", "audio/mpeg", "9")
    assert "transfer-encoding" not in request.headers and request.content == b"mp3 bytes"


async def test_assemblyai_uploads_waits_and_removes_its_copy(audio):
    done = {"status": "completed", "text": "Hello.", "language_code": "en", "words": [{"text": "Hello.", "start": 100, "end": 600, "speaker": "A"}]}
    subject, requests = connected(
        AssemblyAIProvider, ok({"upload_url": "https://cdn.assemblyai.com/upload/1"}), ok({"id": "t1", "status": "queued"}),
        ok({"status": "processing"}), ok(done), ok({}))
    result = await subject.transcribe_file(KEY, FileTranscriptionRequest(audio))
    assert (result.text, result.languages, result.segments) == ("Hello.", ["en"], [Segment("Hello.", 100, 600, "A")])
    assert [(r.method, r.url.path) for r in requests] == [
        ("POST", "/v2/upload"), ("POST", "/v2/transcript"), ("GET", "/v2/transcript/t1"), ("GET", "/v2/transcript/t1"), ("DELETE", "/v2/transcript/t1")]
    assert requests[0].headers["authorization"] == KEY and requests[0].content == b"mp3 bytes"
    body = json.loads(requests[1].content)
    assert body["language_detection"] is True and "language_code" not in body and body["speaker_labels"] is False
    subject, requests = connected(AssemblyAIProvider, ok({"upload_url": "u"}), ok({"id": "t"}), ok({"status": "error", "error": KEY}), ok({}))
    with pytest.raises(ProviderError) as error:
        await subject.transcribe_file(KEY, FileTranscriptionRequest(audio, "hi"))
    assert error.value.code == "PROVIDER_REQUEST_REJECTED" and KEY not in error.value.message
    assert requests[-1].method == "DELETE"


async def test_elevenlabs_file(audio):
    reply = {"text": "Hi you.", "language_code": "eng", "words": [
        {"text": "Hi", "type": "word", "start": 0.1, "end": 0.3, "speaker_id": "speaker_4"}, {"text": " ", "type": "spacing", "start": 0.3, "end": 0.4},
        {"text": "you.", "type": "word", "start": 0.4, "end": 0.7, "speaker_id": "speaker_4"}, {"text": "(door)", "type": "audio_event", "start": 1, "end": 2}]}
    subject, requests = connected(ElevenLabsProvider, ok(reply))
    result = await subject.transcribe_file(KEY, FileTranscriptionRequest(audio, "hi", diarize=True))
    assert result.segments == [Segment("Hi you.", 100, 700, "1")]
    assert requests[0].headers["xi-api-key"] == KEY
    body = requests[0].content
    for name, value in {"model_id": b"scribe_v3", "diarize": b"true", "language_code": b"hi"}.items():
        assert b'name="%s"\r\n\r\n%s\r\n' % (name.encode(), value) in body
    assert b"secret project name" not in body


async def test_speechmatics_file(audio):
    def item(kind, text, start, end, **extra):
        return {"type": kind, "start_time": start, "end_time": end, "alternatives": [{"content": text, "language": "hi", "speaker": "S2"}]} | extra

    reply = {"results": [item("word", "हाँ", 0.2, 0.5), item("punctuation", "।", 0.5, 0.5, attaches_to="previous"), item("word", "ठीक", 0.9, 1.2)]}
    subject, requests = connected(SpeechmaticsProvider, ok({"id": "j1"}, 201), ok({"job": {"status": "running"}}), ok({"job": {"status": "done"}}), ok(reply), ok({}))
    result = await subject.transcribe_file(KEY, FileTranscriptionRequest(audio, diarize=True))
    assert result.text == "हाँ। ठीक" and result.languages == ["hi"]
    assert result.segments == [Segment("हाँ।", 200, 500, "2"), Segment("ठीक", 900, 1200, "2")]
    assert b'"language": "auto"' in requests[0].content and b'"diarization": "speaker"' in requests[0].content
    assert requests[-1].method == "DELETE" and requests[-1].url.path == "/v2/jobs/j1"


async def test_sarvam_file(audio):
    reply = {"transcript": "नमस्कार", "language_code": "mr-IN", "words": [{"text": "नमस्कार", "start": 0.1, "end": 0.9}]}
    subject, requests = connected(SarvamProvider, ok(reply), ok(reply))
    result = await subject.transcribe_file(KEY, FileTranscriptionRequest(audio, "mr"))
    assert (result.text, result.languages, result.segments) == ("नमस्कार", ["mr"], [Segment("नमस्कार", 100, 900)])
    assert requests[0].headers["api-subscription-key"] == KEY and b"mr-IN" in requests[0].content
    await subject.transcribe_file(KEY, FileTranscriptionRequest(audio))
    assert b"unknown" in requests[1].content


async def test_google_signs_in_and_transcribes(audio):
    secret = GoogleProvider().check_credential(json.dumps(ACCOUNT))
    assert set(json.loads(secret)) == {"project_id", "client_email", "private_key"}
    token = ok({"access_token": "ya29.token", "expires_in": 3599})
    reply = {"results": [{"alternatives": [{"transcript": "नमस्ते दुनिया", "words": [
        {"word": "नमस्ते", "endOffset": "0.500s"}, {"word": "दुनिया", "startOffset": "0.500s", "endOffset": "1.100s"}]}], "languageCode": "hi-IN"}, {}]}
    subject, requests = connected(GoogleProvider, token, ok(reply), ok({}))
    result = await subject.transcribe_file(secret, FileTranscriptionRequest(audio, "hi"))
    assert (result.text, result.languages, result.segments) == ("नमस्ते दुनिया", ["hi"], [Segment("नमस्ते दुनिया", 0, 1100)])
    assert str(requests[0].url) == "https://oauth2.googleapis.com/token", "the key file must not choose the address"
    signed, _, signature = parse_qs(requests[0].content.decode())["assertion"][0].rpartition(".")
    PRIVATE_KEY.public_key().verify(base64.urlsafe_b64decode(signature + "=="), signed.encode(), padding.PKCS1v15(), hashes.SHA256())
    assert str(requests[1].url) == "https://us-speech.googleapis.com/v2/projects/my-project-1/locations/us/recognizers/_:recognize"
    assert requests[1].headers["authorization"] == "Bearer ya29.token"
    body = json.loads(requests[1].content)
    assert base64.b64decode(body["content"]) == b"mp3 bytes" and body["config"]["languageCodes"] == ["hi-IN"]
    assert (await subject.transcribe_file(secret, FileTranscriptionRequest(audio))).text == "", "silence has no results"
    assert len(requests) == 3, "the sign-in is reused"


@pytest.mark.parametrize("change", [{"type": "authorized_user"}, {"private_key": "nonsense"}, {"project_id": "../../evil"}, {"client_email": None}])
def test_google_refuses_other_keys(change):
    for text in (json.dumps(ACCOUNT | change), "AIzaSyNotAServiceAccount", "[]"):
        with pytest.raises(ProviderError) as error:
            GoogleProvider().check_credential(text)
        assert error.value.code == "CREDENTIAL_FORMAT"


async def test_google_rejected_sign_in_is_a_credential_problem():
    subject, _ = connected(GoogleProvider, httpx.Response(400, json={"error": "invalid_grant", "error_description": PEM}))
    with pytest.raises(ProviderError) as error:
        await subject.validate_credentials(GoogleProvider().check_credential(json.dumps(ACCOUNT)))
    assert error.value.code == "PROVIDER_CREDENTIALS_INVALID" and "PRIVATE" not in error.value.message


@pytest.mark.parametrize("cls, reply, code", [
    (DeepgramProvider, httpx.Response(402, json={"err_code": "ASR_PAYMENT_REQUIRED", "err_msg": KEY}), "PROVIDER_BILLING"),
    (DeepgramProvider, httpx.Response(401, json={"err_code": "INVALID_AUTH"}), "PROVIDER_CREDENTIALS_INVALID"),
    (AssemblyAIProvider, httpx.Response(422, text="plain text"), "PROVIDER_REQUEST_REJECTED"),
    (ElevenLabsProvider, httpx.Response(401, json={"detail": {"status": "quota_exceeded"}}), "PROVIDER_BILLING"),
    (ElevenLabsProvider, httpx.Response(400, json={"detail": [{"msg": "bad"}]}), "PROVIDER_REQUEST_REJECTED"),
    (SpeechmaticsProvider, httpx.Response(403, json={"code": 403}), "PROVIDER_ACCESS_DENIED"),
    (SarvamProvider, httpx.Response(403, json={"error": {"code": "invalid_api_key_error", "message": KEY}}), "PROVIDER_CREDENTIALS_INVALID"),
    (DeepgramProvider, httpx.Response(200, json={"results": {"channels": []}}), "PROVIDER_BAD_RESPONSE"),
    (ElevenLabsProvider, httpx.Response(200, json={"text": "x"}), "PROVIDER_BAD_RESPONSE"),
    (SarvamProvider, httpx.Response(200, json={"words": [{"text": "a"}]}), "PROVIDER_BAD_RESPONSE"),
    (AssemblyAIProvider, httpx.Response(200, json=[1]), "PROVIDER_BAD_RESPONSE"),
])
async def test_failures_are_named_without_repeating_the_key(audio, caplog, cls, reply, code):
    subject, _ = connected(cls, reply)
    with pytest.raises(ProviderError) as error:
        await subject.transcribe_file(KEY, FileTranscriptionRequest(audio))
    assert error.value.code == code
    assert KEY not in error.value.message + caplog.text


async def test_key_checks_only_read():
    for cls, path in ((DeepgramProvider, "/v1/projects"), (AssemblyAIProvider, "/v2/transcript"), (ElevenLabsProvider, "/v1/models"), (SpeechmaticsProvider, "/v2/jobs")):
        subject, requests = connected(cls, ok({}))
        await subject.validate_credentials(KEY)
        assert [(r.method, r.url.path) for r in requests] == [("GET", path)]


def test_declared_abilities_match_what_is_built():
    for provider in all_providers():
        offered = provider.capabilities
        assert offered.streaming_transcription == bool(provider.live_model) == bool(offered.live_languages), provider.key
        assert offered.streaming_transcription or not offered.live_diarization
        assert offered.max_file_bytes is None or provider.limits.max_bytes < offered.max_file_bytes
        assert offered.max_duration_seconds is None or provider.limits.max_part_ms < offered.max_duration_seconds * 1000
    assert [p.key for p in all_providers() if p.capabilities.streaming_transcription] == ["openai", "deepgram", "assemblyai"]
    assert [p.key for p in all_providers() if p.capabilities.live_diarization] == ["deepgram"]


def test_words_become_readable_segments():
    words = [Word("One", 0, 100), Word("two.", 100, 200), Word("Three", 300, 400), Word("later", 2000, 2100), Word("other", 2100, 2200, "2")]
    assert [s.text for s in group_words(words)] == ["One two.", "Three", "later", "other"]
    assert all(len(s.text) <= 160 for s in group_words([Word("abcdefghi", i * 10, i * 10 + 10) for i in range(200)]))


# Live


class Service:
    """A local WebSocket server that plays the provider's part."""

    def __init__(self, script):
        self.script, self.received, self.path, self.auth = script, [], "", ""

    async def __aenter__(self):
        async def handle(socket):
            self.path, self.auth = socket.request.path, socket.request.headers.get("Authorization")
            await self.script(self, socket)

        self.server = await serve(handle, "127.0.0.1", 0)
        self.url = f"ws://127.0.0.1:{self.server.sockets[0].getsockname()[1]}"
        return self

    async def __aexit__(self, *_):
        self.server.close()
        await self.server.wait_closed()


async def say_and_finish(subject, pcm_blocks, diarize=False):
    """Send audio, finish, and return everything heard."""
    session = await subject.open_stream(KEY, "hi", diarize)
    heard = []

    async def listen():
        async for text in session.events():
            heard.append(text)

    listening = asyncio.create_task(listen())
    for block in pcm_blocks:
        await session.send_audio(block)
    await session.finish()
    await asyncio.wait_for(listening, 5)
    await session.close()
    return heard


async def test_live_deepgram(monkeypatch):
    async def script(service, socket):
        def results(text, final, start):
            return json.dumps({"type": "Results", "start": start, "duration": 1.0, "is_final": final, "channel": {"alternatives": [{"transcript": text}]}})

        async for message in socket:
            service.received.append(message)
            if isinstance(message, bytes):
                await socket.send(results("नम", False, 0.0))
            elif json.loads(message)["type"] == "CloseStream":
                await socket.send(results("नमस्ते", True, 0.5))
                await socket.send(json.dumps({"type": "Metadata"}))
                return

    async with Service(script) as service:
        monkeypatch.setattr(DeepgramProvider, "live_url", f"{service.url}/v1/listen")
        heard = await say_and_finish(DeepgramProvider(), [b"\1\0" * 1600])
    assert [(t.text, t.is_final, t.start_ms, t.end_ms) for t in heard] == [("नम", False, 0, 1000), ("नमस्ते", True, 500, 1500)]
    query = parse_qs(urlparse(service.path).query)
    assert query["encoding"] == ["linear16"] and query["sample_rate"] == ["16000"] and query["language"] == ["hi"]
    assert "diarize_model" not in query, "speaker labels cost extra, so they are only asked for when chosen"
    assert service.auth == f"Token {KEY}" and service.received[0] == b"\1\0" * 1600


async def test_live_deepgram_splits_text_where_the_speaker_changes(monkeypatch):
    def word(text, start, speaker):
        return {"word": text.lower().strip(".?"), "punctuated_word": text, "start": start, "end": start + 0.4, "speaker": speaker}

    def results(final, start, *words):
        text = " ".join(w["punctuated_word"] for w in words)
        return json.dumps({"type": "Results", "start": start, "duration": 2.0, "is_final": final, "channel": {"alternatives": [{"transcript": text, "words": words}]}})

    async def script(_, socket):
        async for message in socket:
            if isinstance(message, bytes):
                await socket.send(results(False, 0.0, word("Ready?", 0.1, 0), word("Yes.", 0.6, 0)))
            else:
                await socket.send(results(True, 0.0, word("Ready?", 0.1, 0), word("Yes.", 0.6, 1), word("I am.", 1.1, 1)))
                await socket.send(results(True, 2.0, word("Good.", 2.5, 0)))
                await socket.send(results(True, 4.0))
                return

    async with Service(script) as service:
        monkeypatch.setattr(DeepgramProvider, "live_url", f"{service.url}/v1/listen")
        heard = await say_and_finish(DeepgramProvider(), [b"\1\0" * 1600], diarize=True)
    query = parse_qs(urlparse(service.path).query)
    assert query["diarize_model"] == ["latest"] and "diarize" not in query
    assert heard == [
        LiveText("Ready? Yes.", False, 0, 2000), LiveText("Ready?", True, 100, 500, "1"), LiveText("Yes. I am.", True, 600, 1500, "2"),
        LiveText("Good.", True, 2000, 4000, "1"), LiveText("", True, 4000, 6000)]


async def test_live_assemblyai(monkeypatch):
    async def script(service, socket):
        await socket.send(json.dumps({"type": "Begin", "id": "x"}))
        async for message in socket:
            service.received.append(message)
            if isinstance(message, bytes):
                await socket.send(json.dumps({"type": "Turn", "end_of_turn": False, "transcript": "Hello", "words": [
                    {"text": "Hello", "start": 10, "end": 200, "word_is_final": True}, {"text": "wor", "start": 200, "end": 300, "word_is_final": False}]}))
            else:
                await socket.send(json.dumps({"type": "Turn", "end_of_turn": True, "transcript": "Hello, world.", "words": [{"text": "Hello,", "start": 10, "end": 200}, {"text": "world.", "start": 200, "end": 400}]}))
                await socket.send(json.dumps({"type": "Termination"}))

    async with Service(script) as service:
        monkeypatch.setattr(AssemblyAIProvider, "live_url", f"{service.url}/v3/ws")
        heard = await say_and_finish(AssemblyAIProvider(), [b"\1\0" * 1600])
    assert [(t.text, t.is_final, t.start_ms, t.end_ms) for t in heard] == [("Hello wor", False, 10, 300), ("Hello, world.", True, 10, 400)]
    assert json.loads(service.received[-1]) == {"type": "Terminate"}
    assert parse_qs(urlparse(service.path).query)["language_codes"] == ["hi"]


async def test_live_openai_commits_turns_and_matches_them_by_item(monkeypatch):
    async def script(service, socket):
        commits = 0
        async for message in socket:
            message = json.loads(message)
            service.received.append(message)
            if message["type"] != "input_audio_buffer.commit":
                continue
            commits += 1
            await socket.send(json.dumps({"type": "input_audio_buffer.committed", "item_id": f"i{commits}"}))
            if commits == 2:  # The second turn is finished first.
                for item in ("i2", "i1"):
                    await socket.send(json.dumps({"type": "conversation.item.input_audio_transcription.delta", "item_id": item, "delta": "Fi"}))
                    await socket.send(json.dumps({"type": "conversation.item.input_audio_transcription.completed", "item_id": item, "transcript": f"Text {item}."}))

    loud, quiet = b"\x00\x20" * 2400, b"\0\0" * 2400
    async with Service(script) as service:
        monkeypatch.setattr(OpenAIProvider, "live_url", service.url)
        heard = await say_and_finish(OpenAIProvider(), [loud] * 30 + [quiet] * 6 + [loud] * 5)
    assert [(t.text, t.start_ms, t.end_ms) for t in heard if t.is_final] == [("Text i2.", 3500, 4100), ("Text i1.", 0, 3500)]
    settings = service.received[0]["session"]["audio"]["input"]
    assert settings == {"format": {"type": "audio/pcm", "rate": 24000}, "transcription": {"model": "gpt-live-transcribe", "languages": ["hi"]}, "turn_detection": None}
    assert base64.b64decode(service.received[1]["audio"]) == loud


async def test_live_connection_problems_are_named(monkeypatch):
    async def drop(_, socket):
        await socket.close(1011)

    async def refuse(_, socket):
        await socket.close(1008)

    async def fail(_, socket):
        await socket.send(json.dumps({"type": "error", "error": {"type": "invalid_request_error", "code": "invalid_api_key", "message": KEY}}))
        await socket.wait_closed()

    for script, code in ((drop, "PROVIDER_CONNECTION_LOST"), (refuse, "PROVIDER_CREDENTIALS_INVALID"), (fail, "PROVIDER_CREDENTIALS_INVALID")):
        async with Service(script) as service:
            monkeypatch.setattr(OpenAIProvider, "live_url", service.url)
            with pytest.raises(ProviderError) as error:
                session = await OpenAIProvider().open_stream(KEY, None)
                async for _ in session.events():
                    pass
            assert error.value.code == code and KEY not in error.value.message
    monkeypatch.setattr(DeepgramProvider, "live_url", "ws://127.0.0.1:9/v1/listen")
    with pytest.raises(ProviderError) as error:
        await DeepgramProvider().open_stream(KEY, None)
    assert (error.value.code, error.value.retryable) == ("PROVIDER_UNREACHABLE", True)
    with pytest.raises(ProviderError) as error:
        await SarvamProvider().open_stream(KEY, None)
    assert error.value.code == "PROVIDER_NO_LIVE"


def test_certificates_are_checked_against_the_windows_list(monkeypatch):
    used = {}
    monkeypatch.setattr(httpx, "AsyncClient", lambda **options: used.update(options))
    DeepgramProvider().client(KEY)
    trust = used["verify"]
    assert trust.verify_mode is ssl.CERT_REQUIRED and trust.check_hostname
    windows = {certificate for certificate, encoding, _ in ssl.enum_certificates("ROOT") if encoding == "x509_asn"}
    assert windows & set(trust.get_ca_certs(binary_form=True))
