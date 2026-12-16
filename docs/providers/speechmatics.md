# Speechmatics: file transcription

Checked against the official documentation on 2026-12-16 (`https://docs.speechmatics.com`, `https://www.speechmatics.com/pricing`). Status: implemented, tested against sample replies, **live test with a real key pending**.

| Topic | Finding |
|---|---|
| Sign-in | `Authorization: Bearer <key>` |
| Files | `POST https://eu1.asr.api.speechmatics.com/v2/jobs`, then poll the job and read `/transcript?format=json-v2` |
| Model | `enhanced` |
| Limits | Under 1 GB. Trivim sends at most 200 MB and 2 hours per request. |
| Languages | `auto` or a code. Hindi and Marathi are listed. |
| Timestamps | Per word |
| Speaker labels | `diarization: speaker` |
| Live | A realtime service exists. Not implemented, so Speechmatics is not listed under Live text. |
| Price | $0.75 per hour |

Audio goes to the European region (`eu1`). Connection test: `GET /v2/jobs?limit=1`. After every job Trivim asks Speechmatics to delete it.
