# Sarvam AI: file transcription

Checked against the official documentation on 2026-12-16 (`https://docs.sarvam.ai`, `https://docs.sarvam.ai/api-reference-docs/pricing`). Status: implemented, tested against sample replies, **live test with a real key pending**.

| Topic | Finding |
|---|---|
| Sign-in | `api-subscription-key: <key>` |
| Files | `POST https://api.sarvam.ai/speech-to-text`, multipart |
| Model | `saaras:v4` in `transcribe` mode |
| Limits | 30 seconds per request. Trivim cuts at pauses into parts of at most 28 seconds. A word may be lost or split where no pause exists. |
| Languages | Detected, or en, hi, mr, bn, gu, kn, ta and te, each as spoken in India |
| Timestamps | Per word |
| Speaker labels | Not available on this request type |
| Live | Not implemented, so Sarvam AI is not listed under Live text. |
| Price | ₹0.49 per minute |

No request is documented that checks a key without using credit, so there is no connection test. A wrong key shows up at the first transcription.
