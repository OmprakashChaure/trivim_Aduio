# Deepgram: file and live transcription

Checked against the official documentation on 2026-12-16 (`https://developers.deepgram.com/docs` and `/reference`, `https://deepgram.com/pricing`). Status: implemented, tested against sample replies, **live text used once with a real key (English, system audio); files pending**.

| Topic | Finding |
|---|---|
| Sign-in | `Authorization: Token <key>` |
| Files | `POST https://api.deepgram.com/v1/listen`, audio as the raw body |
| Live | `wss://api.deepgram.com/v1/listen`, linear16 mono, `KeepAlive`, `Finalize` and `CloseStream` messages |
| Model | `nova-3` for both |
| Languages | One language code, or `multi` for detection across languages. Trivim offers en, hi, mr, bn, gu, kn, ta, te, fr, de and es. |
| Timestamps | Per word |
| Speaker labels | `diarize_model=latest` for files and live text, sent only when **Label speakers** is on. Each word then carries a `speaker` number from 0. `diarize=true` is deprecated. |
| Price | Files $0.0043 per minute for one language, $0.0052 for `multi`. Live $0.0048 and $0.0058. Speaker labels on live text cost $0.0020 per minute more. |
| Not stated | Largest file and longest recording. Trivim sends at most 200 MB and 2 hours per request. |

## How Trivim uses it

- Connection test: `GET /v1/projects`. No audio is sent.
- "Detect automatically" uses `multi`, which does not cover every language above. Choose the language when you know it, above all for Marathi.
- Live passages are split where the speaker changes. Deepgram numbers speakers separately on each connection, so Trivim never joins numbers across a reconnect or between microphone and system audio.
- Speaker labels have been tested with sample replies only, not with a real recording.
