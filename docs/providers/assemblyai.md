# AssemblyAI: file and live transcription

Checked against the official documentation on 2026-12-16 (`https://www.assemblyai.com/docs`, `https://www.assemblyai.com/pricing`). Status: implemented, tested against sample replies, **live test with a real key pending**.

| Topic | Finding |
|---|---|
| Sign-in | `Authorization: <key>`, without a prefix |
| Files | `POST /v2/upload`, then `POST /v2/transcript`, then poll `GET /v2/transcript/{id}` at `https://api.assemblyai.com` |
| Live | `wss://streaming.assemblyai.com/v3/ws`, PCM16 mono. Audio may arrive at most about 1.25 times faster than real time. A session lasts up to 3 hours. |
| Models | Files: `assemblyai-stt-3-7`, falling back to `universal-2` for languages it lacks. Live: `assemblyai-stt-3-7-realtime`. |
| Languages | Files: detected or chosen. Live: `language_codes` guides detection and does not force a language. |
| Timestamps | Per word, in milliseconds |
| Speaker labels | Files: `speaker_labels`. Not used for live text. |
| Price | $0.21 per hour for files, $0.30 per hour live |

## How Trivim uses it

- Connection test: `GET /v2/transcript?limit=1`. No audio is sent.
- After every file job, including a failed or cancelled one, Trivim asks AssemblyAI to delete the transcript.
- Cancelling stops the waiting and requests deletion. Work already done may still be billed.
