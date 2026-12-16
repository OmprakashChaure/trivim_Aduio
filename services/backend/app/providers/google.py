"""Google Cloud Speech-to-Text V2. Verified facts and sources: docs/providers/google.md."""
from __future__ import annotations

import base64
import json
import re
import time
from typing import Any

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from app.providers.base import (
    FileTranscriptionRequest, ProviderCapabilities, ProviderError, TranscriptionResult, UploadLimits, Word, group_words, seconds_to_ms,
)
from app.providers.http import HttpProvider, text_of

MODEL = "chirp_3"
LOCATION = "us"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # Fixed, so a tampered key file cannot redirect the request.
SCOPE = "https://www.googleapis.com/auth/cloud-platform"
REGIONS = {"en": "US", "hi": "IN", "mr": "IN", "bn": "IN", "gu": "IN", "kn": "IN", "ta": "IN", "te": "IN", "fr": "FR", "de": "DE", "es": "ES"}
ERRORS = {
    "UNAUTHENTICATED": "PROVIDER_CREDENTIALS_INVALID", "PERMISSION_DENIED": "PROVIDER_ACCESS_DENIED", "RESOURCE_EXHAUSTED": "PROVIDER_RATE_LIMITED",
}


def _private_key(pem: str) -> rsa.RSAPrivateKey:
    key = serialization.load_pem_private_key(pem.encode(), None)
    if not isinstance(key, rsa.RSAPrivateKey):
        raise ValueError("not an RSA key")
    return key


def _encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class GoogleProvider(HttpProvider):
    key = "google"
    name = "Google Cloud"
    model = MODEL
    base_url = f"https://{LOCATION}-speech.googleapis.com/v2"
    credential_label = "Service account key (JSON)"
    capabilities = ProviderCapabilities(
        file_transcription=True,
        streaming_transcription=False,
        diarization=False,
        word_timestamps=True,
        segment_timestamps=True,
        automatic_language_detection=True,
        supported_languages=list(REGIONS),
        supported_file_types=["flac", "mp3", "wav"],
        max_file_bytes=10_000_000,
        max_duration_seconds=60,
        supports_separate_channels=False,
    )
    # Longer requests need a Cloud Storage bucket. 7 MB becomes about 9.4 MB once encoded.
    limits = UploadLimits(max_bytes=7_000_000, max_part_ms=55_000, split_window_ms=20_000, direct_suffixes=frozenset({".flac", ".mp3", ".wav"}))

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        super().__init__(transport)
        self._token: tuple[str, str, float] | None = None  # secret, token, expiry

    def headers(self, secret: str) -> dict[str, str]:
        return {}

    def check_credential(self, secret: str) -> str:
        """Keep only the three fields that are needed."""
        try:
            data = json.loads(secret)
            kept = {name: data[name] for name in ("project_id", "client_email", "private_key")}
            # The project goes into a web address, so its form is checked too.
            if data["type"] != "service_account" or not re.fullmatch(r"[a-z0-9.:-]{4,100}", kept["project_id"]) or "@" not in kept["client_email"]:
                raise ValueError
            _private_key(kept["private_key"])
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ProviderError("CREDENTIAL_FORMAT", "That is not a service account key. Paste the whole contents of the JSON key file from Google Cloud.") from None
        return json.dumps(kept)

    def classify(self, status: int, body: Any) -> str | None:
        return ERRORS.get(body["error"].get("status"))

    async def _access_token(self, client: httpx.AsyncClient, secret: str) -> str:
        if self._token and self._token[0] == secret and self._token[2] > time.time() + 120:
            return self._token[1]
        account, now = json.loads(secret), int(time.time())
        claims = {"iss": account["client_email"], "scope": SCOPE, "aud": TOKEN_URL, "iat": now, "exp": now + 3600}
        unsigned = ".".join(_encode(json.dumps(part).encode()) for part in ({"alg": "RS256", "typ": "JWT"}, claims))
        signature = _private_key(account["private_key"]).sign(unsigned.encode(), padding.PKCS1v15(), hashes.SHA256())
        form = {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": f"{unsigned}.{_encode(signature)}"}
        try:
            response = await self.send(client, "POST", TOKEN_URL, data=form, retries=0, timeout=20)
        except ProviderError as error:
            if error.code == "PROVIDER_REQUEST_REJECTED":  # 400 here means a deleted key or a wrong computer clock.
                raise ProviderError("PROVIDER_CREDENTIALS_INVALID", "Google Cloud rejected the service account key. Check it in Providers, and check that this computer's clock is right.") from None
            # No audio has been sent yet, so the warning about double charges would mislead.
            raise self.error("PROVIDER_UNREACHABLE") if error.code in ("PROVIDER_TIMEOUT", "PROVIDER_CONNECTION_LOST") else error from None
        token, lifetime = self.read(response, lambda body: (text_of(body["access_token"]), int(body["expires_in"])))
        self._token = (secret, token, time.time() + lifetime)
        return token

    async def validate_credentials(self, secret: str) -> None:
        """Shows that the key is accepted. Whether the Speech-to-Text API is enabled is only known on first use."""
        self._token = None
        async with self.client(secret) as client:
            await self._access_token(client, secret)

    async def transcribe_file(self, secret: str, request: FileTranscriptionRequest) -> TranscriptionResult:
        language = f"{request.language}-{REGIONS[request.language]}" if request.language else "auto"
        payload = {
            "config": {
                "autoDecodingConfig": {}, "model": MODEL, "languageCodes": [language],
                "features": {"enableAutomaticPunctuation": True, "enableWordTimeOffsets": True},
            },
            "content": base64.b64encode(request.audio_path.read_bytes()).decode(),
        }
        url = f"/projects/{json.loads(secret)['project_id']}/locations/{LOCATION}/recognizers/_:recognize"
        async with self.client(secret) as client:
            token = await self._access_token(client, secret)
            response = await self.send(client, "POST", url, json=payload, headers={"Authorization": f"Bearer {token}"})
        return self.read(response, _parse)


def _parse(body: Any) -> TranscriptionResult:
    texts: list[str] = []
    languages: list[str] = []
    words: list[Word] = []
    for result in body.get("results") or []:
        if not result.get("alternatives"):
            continue
        best = result["alternatives"][0]
        texts.append(text_of(best.get("transcript", "")))
        language = (result.get("languageCode") or "").split("-")[0].lower()
        if language and language not in languages:
            languages.append(language)
        # Google leaves a zero start offset out of its JSON.
        words += [
            Word(text_of(w["word"]), seconds_to_ms(w.get("startOffset", 0)), seconds_to_ms(w["endOffset"]))
            for w in best.get("words") or [] if "endOffset" in w
        ]
    return TranscriptionResult(" ".join(filter(None, texts)), languages, group_words(words))
