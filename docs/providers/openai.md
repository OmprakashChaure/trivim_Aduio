# OpenAI: file and live transcription

Verified against official documentation on 2026-12-16. Status: implemented, **live test with a real key pending**.

Sources (all under `https://developers.openai.com/api/`): `docs/guides/speech-to-text`, `reference/resources/audio/subresources/transcriptions/methods/create`, `docs/models/gpt-transcribe`, `docs/guides/error-codes`, `docs/pricing`, `docs/deprecations`, `docs/guides/your-data`, `reference/resources/models/methods/retrieve`.

## Verified facts

| Topic | Finding |
|---|---|
| Endpoint | `POST https://api.openai.com/v1/audio/transcriptions`, multipart, `Authorization: Bearer` |
| Model | `gpt-transcribe`, the recommended model. `whisper-1` and the `gpt-4o-*transcribe*` models are deprecated and shut down by 2027-02-26, so they are not used. |
| Formats | flac, mp3, mp4, mpeg, mpga, m4a, ogg, wav, webm. Not listed: **mov, aac** |
| Size | Up to 25 MB per file |
| Languages | Optional `languages[]` hints (ISO 639-1, some 639-3 and regional codes). Unsupported codes are rejected. Detected languages are returned as `languages: [{code}]`, possibly empty. |
| Response | `text`, `languages`, `usage` |
| Timestamps | Documented only for `whisper-1`; not offered |
| Diarization | Documented only for `gpt-4o-transcribe-diarize`; not offered |
| Errors | 401 bad key; 403 region; 429 rate limit or billing (told apart by `error.code`); 500 and 503 retryable. Honour `Retry-After`. |
| Price | $0.0045 per minute |
| Data | API data is not used for training unless opted in. The transcription endpoint lists no abuse-monitoring retention. |

## Not stated in the documentation

- Maximum audio duration per request. Trivim sends at most 20 minutes at a time as a precaution.
- The full language list, including Hindi and Marathi. Check both in the live test.
- Maximum `prompt` length. Trivim sends at most 200 characters.
- The response status for oversized uploads. 413 is handled anyway.
- Which permission a restricted key needs for the connection test.

## How Trivim uses it

- **Connection test:** `GET /v1/models/gpt-transcribe`. No audio is sent.
- **Direct upload:** only when the file is an audio-only flac, mp3, m4a, ogg or wav whose content matches its extension, under 24 MB and no longer than 20 minutes.
- **Otherwise:** FFmpeg makes a temporary mono 16 kHz 64 kbit/s MP3. Video pictures and metadata are never uploaded.
- **Over 20 minutes:** split at the longest silence in the last 3 minutes of each part. If there is no silence there, the cut is made at 20 minutes and may fall inside a sentence. The end of each part's text is sent as `prompt` for the next.
- **Retries:** at most two, for connection failures, rate limits and 5xx. Timeouts and dropped connections are not retried automatically because the request may already have been billed.
- **Failure part-way through a long file:** nothing is saved, and trying again sends every part again.

## Live text

Sources: `docs/guides/realtime-transcription`, `docs/models/gpt-live-transcribe`.

| Topic | Finding |
|---|---|
| Endpoint | `wss://api.openai.com/v1/realtime?intent=transcription`, `Authorization: Bearer` |
| Model | `gpt-live-transcribe` |
| Audio | PCM16 mono, 24 kHz |
| Passages | Trivim ends each passage itself at a pause. Results may complete out of order; each keeps its own place in the audio. |
| Timestamps | None in the reply. The start and end shown are those of the audio Trivim sent for the passage. |
| Price | $0.017 per minute |

**Contradiction in the documentation:** the guide describes this model on the realtime endpoint, but the model page lists `v1/realtime` as not supported. Only a test with a real key can settle it. If OpenAI refuses, Trivim shows the error and keeps recording.
