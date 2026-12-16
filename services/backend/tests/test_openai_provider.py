"""OpenAI adapter against mocked HTTP. This does not prove the live service works."""
import httpx
import pytest

from app.providers import openai
from app.providers.base import FileTranscriptionRequest, ProviderError
from app.providers.openai import OpenAIProvider

KEY = "sk-test-THIS-IS-NOT-A-REAL-KEY-0123456789"


@pytest.fixture
def audio(tmp_path):
    path = tmp_path / "secret project name.mp3"
    path.write_bytes(b"mp3 bytes")
    return path


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    recorded = []

    async def sleep(seconds):
        recorded.append(seconds)

    monkeypatch.setattr(openai.asyncio, "sleep", sleep)
    return recorded


def provider(*replies):
    """Reply with each item in turn; exceptions are raised as transport failures."""
    requests, queue = [], list(replies)

    def handler(request):
        request.read()
        requests.append(request)
        reply = queue.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    return OpenAIProvider(httpx.MockTransport(handler)), requests


def failure(status, code=None, kind=None, param=None, **headers):
    body = {"error": {"message": f"Incorrect API key provided: {KEY}", "type": kind, "param": param, "code": code}}
    return httpx.Response(status, json=body, headers={k.replace("_", "-"): v for k, v in headers.items()})


SUCCESS = {"text": " नमस्ते, let's begin. ", "languages": [{"code": "hi"}, {"code": "en"}], "usage": {"type": "duration", "seconds": 3}}


async def test_request_matches_the_documented_shape(audio):
    subject, requests = provider(httpx.Response(200, json=SUCCESS))
    result = await subject.transcribe_file(KEY, FileTranscriptionRequest(audio, "hi", "x" * 500))
    assert result.text == "नमस्ते, let's begin."
    assert result.languages == ["hi", "en"]
    request, body = requests[0], requests[0].content
    assert (request.method, str(request.url)) == ("POST", "https://api.openai.com/v1/audio/transcriptions")
    assert request.headers["authorization"] == f"Bearer {KEY}"
    for field, value in {"model": b"gpt-transcribe", "response_format": b"json", "languages[]": b"hi", "prompt": b"x" * 200}.items():
        assert b'name="%s"\r\n\r\n%s\r\n' % (field.encode(), value) in body
    assert b'filename="audio.mp3"' in body and b"mp3 bytes" in body
    assert b"secret project name" not in body


async def test_optional_fields_are_left_out(audio):
    subject, requests = provider(httpx.Response(200, json={"text": "hi", "languages": []}))
    assert (await subject.transcribe_file(KEY, FileTranscriptionRequest(audio))).languages == []
    assert b"languages" not in requests[0].content and b"prompt" not in requests[0].content


@pytest.mark.parametrize("reply, code, retryable", [
    (failure(401, "invalid_api_key"), "PROVIDER_CREDENTIALS_INVALID", False),
    (failure(403), "PROVIDER_ACCESS_DENIED", False),
    (failure(404, "model_not_found"), "PROVIDER_MODEL_UNAVAILABLE", False),
    (failure(413), "PROVIDER_FILE_TOO_LARGE", False),
    (failure(429, "credit_balance_exhausted"), "PROVIDER_BILLING", False),
    (failure(429, None, "insufficient_quota"), "PROVIDER_BILLING", False),
    (failure(400, "invalid_value", param="languages[0]"), "PROVIDER_LANGUAGE_REJECTED", False),
    (failure(400), "PROVIDER_REQUEST_REJECTED", False),
    (httpx.Response(400, text="<html>"), "PROVIDER_REQUEST_REJECTED", False),
    (httpx.Response(200, text="not json"), "PROVIDER_BAD_RESPONSE", True),
    (httpx.Response(200, json={"words": []}), "PROVIDER_BAD_RESPONSE", True),
    (httpx.Response(200, json={"text": None}), "PROVIDER_BAD_RESPONSE", True),
    (httpx.ReadTimeout("slow"), "PROVIDER_TIMEOUT", True),
    (httpx.RemoteProtocolError("dropped"), "PROVIDER_CONNECTION_LOST", True),
])
async def test_failures_that_must_not_be_resent(audio, caplog, reply, code, retryable):
    subject, requests = provider(reply)
    with pytest.raises(ProviderError) as error:
        await subject.transcribe_file(KEY, FileTranscriptionRequest(audio))
    assert (error.value.code, error.value.retryable) == (code, retryable)
    assert len(requests) == 1
    assert KEY not in error.value.message + repr(error.value) + caplog.text


@pytest.mark.parametrize("make_reply, code", [
    (lambda: failure(429, "rate_limit_exceeded"), "PROVIDER_RATE_LIMITED"),
    (lambda: failure(500), "PROVIDER_SERVER_ERROR"),
    (lambda: failure(503, "server_is_overloaded"), "PROVIDER_SERVER_ERROR"),
    (lambda: httpx.ConnectError("offline"), "PROVIDER_UNREACHABLE"),
])
async def test_temporary_failures_are_retried_a_limited_number_of_times(audio, make_reply, code):
    subject, requests = provider(*(make_reply() for _ in range(3)))
    with pytest.raises(ProviderError) as error:
        await subject.transcribe_file(KEY, FileTranscriptionRequest(audio))
    assert (error.value.code, len(requests)) == (code, 3)
    subject, requests = provider(make_reply(), httpx.Response(200, json=SUCCESS))
    assert (await subject.transcribe_file(KEY, FileTranscriptionRequest(audio))).text
    assert b"mp3 bytes" in requests[1].content, "the file must be sent again in full"


async def test_retry_after_is_respected(audio, waits):
    subject, _ = provider(failure(429, retry_after="7"), httpx.Response(200, json=SUCCESS))
    await subject.transcribe_file(KEY, FileTranscriptionRequest(audio))
    assert waits == [7]
    subject, requests = provider(failure(429, retry_after="3600"))
    with pytest.raises(ProviderError):
        await subject.transcribe_file(KEY, FileTranscriptionRequest(audio))
    assert len(requests) == 1


async def test_connection_check_sends_no_audio():
    subject, requests = provider(httpx.Response(200, json={"id": "gpt-transcribe"}))
    await subject.validate_credentials(KEY)
    assert (requests[0].method, requests[0].url.path) == ("GET", "/v1/models/gpt-transcribe")
    for reply, code in ((failure(401), "PROVIDER_CREDENTIALS_INVALID"), (httpx.ConnectTimeout("x"), "PROVIDER_UNREACHABLE")):
        with pytest.raises(ProviderError) as error:
            await provider(reply)[0].validate_credentials(KEY)
        assert error.value.code == code
