# ElevenLabs: file transcription

Checked against the official documentation on 2026-12-16 (`https://elevenlabs.io/docs`, `https://elevenlabs.io/pricing/api`). Status: implemented, tested against sample replies, **live test with a real key pending**.

| Topic | Finding |
|---|---|
| Sign-in | `xi-api-key: <key>` |
| Files | `POST https://api.elevenlabs.io/v1/speech-to-text`, multipart |
| Model | `scribe_v3` |
| Limits | Under 5 GB. Trivim sends at most 200 MB and 2 hours per request. |
| Languages | Detected or chosen. The pages read do not name Hindi or Marathi explicitly. |
| Timestamps | Per word |
| Speaker labels | `diarize=true` |
| Live | A realtime service exists. Not implemented, so ElevenLabs is not listed under Live text. |
| Price | $0.20 per hour |

Connection test: `GET /v1/models`. No audio is sent. A key restricted to speech-to-text may fail this test and still work.
