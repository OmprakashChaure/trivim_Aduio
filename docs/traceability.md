# Requirement traceability

Every requirement is implemented, apart from the differences listed in `docs/decisions/design-decisions.md`. "Implemented" does not mean "proven", so the table shows how far each one has been checked. Evidence: `docs/test-report.md`.

- **Automated test:** a repeatable test. Provider replies in these tests are samples.
- **Checked in the app:** exercised in the installed app on Windows 10, unless the cell says otherwise.
- **Not verified:** still open.

Paths starting with `app/` are in `services/backend/`, `src/` and `src-tauri/` in `apps/desktop/`. Python tests are in `services/backend/tests/`.

| ID | Requirement | Code | Automated test | Checked in the app | Not verified |
|---|---|---|---|---|---|
| FR-001 | Views | `apps/desktop/src/App.tsx`, `src/views/` | `tests/views.test.tsx` | Yes | - |
| FR-002 | Nine file formats | `app/media.py`, `app/services/audio.py` | `test_media_files.py` | Yes | - |
| FR-003 | Content is checked | `app/media.py` | `test_media_files.py` | Yes | - |
| FR-004 | Originals kept | `app/api/recordings.py` | `test_api.py`, `test_library.py` | Yes | - |
| FR-005 | Microphone, system, both | `app/capture/`, `app/services/capture.py` | `test_capture.py` | Partly | A voice through a real microphone |
| FR-006 | Choice of provider | `app/providers/`, `src/views/TranscriptPanel.tsx` | `test_providers.py` | Partly | One model per provider (decision 6); real use |
| FR-007 | Languages | `app/providers/` | `test_providers.py` | No | Real use |
| FR-008 | Interim and final text | `app/services/live.py`, `src/useCapture.ts` | `test_capture.py`, `views.test.tsx` | Deepgram, system audio | Microphone speech; OpenAI and AssemblyAI |
| FR-009 | Segments, times, speakers | `app/repositories/transcripts.py`, `app/providers/deepgram.py`, `app/services/capture.py` | `test_transcripts.py`, `test_capture.py`, `test_providers.py` | Deepgram live, with times | Speakers, with a real recording of two or more people |
| FR-010 | Editing keeps the original | `app/repositories/transcripts.py` | `test_transcripts.py` | Development app | - |
| FR-011 | Transcript search | `app/repositories/transcripts.py` | `test_transcripts.py` | Development app | - |
| FR-012 | Five export formats | `app/exports/` | `test_transcripts.py` | Sample data | - |
| FR-013 | Playback follows the text | `src/views/TranscriptEditor.tsx`, `app/services/playback.py` | `test_transcripts.py` | Development app | - |
| FR-014 | History | `app/repositories/recordings.py`, `src/views/Library.tsx` | `test_transcripts.py` | Yes | - |
| FR-015 | Deletion | `app/api/recordings.py`, `app/api/transcripts.py` | `test_library.py`, `test_transcripts.py` | Yes | - |
| FR-016 | Tray, start-up, indicator | `src-tauri/src/main.rs`, `src/views/SettingsView.tsx` | None | Partly | Tray menu clicks |
| FR-017 | Keys in Credential Manager | `app/core/credentials.py` | `test_transcription.py`, `test_transcripts.py` | Yes | - |
| FR-018 | Connection test | `app/providers/http.py` | `test_providers.py`, `test_openai_provider.py` | OpenAI refused a fake key; Deepgram accepted a real one | The other providers |
| FR-019 | Declared abilities | `app/providers/base.py` | `test_providers.py` | Yes | Real use |
| FR-020 | Cancelling | `app/services/transcription.py`, `app/services/live.py` | `test_transcription.py` | No | Real provider job |
| FR-021 | Logs and diagnostics | `app/main.py`, `app/api/settings.py` | `test_transcription.py` (no key on disk) | Yes | - |
| FR-022 | Service starts and stops | `src-tauri/src/main.rs` | `test_library.py` | Yes | - |
| FR-023 | Installer and uninstaller | `scripts/build-installer.ps1`, `src-tauri/installer-hooks.nsh` | None | Partly | Uninstall while running; clean computer |
| FR-024 | No dead update control | None shown | None | Yes | - |

## Acceptance criteria (SRS 11)

| Criterion | Status |
|---|---|
| Installs and starts on clean Windows 10 and 11 without developer tools | **Partly.** Windows 10 on the development computer with a bare `PATH`. No clean computer, no Windows 11. |
| A provider can be set up; the key is not in SQLite or logs | **Met.** Deepgram accepted a real key. A test scans the database, logs and settings for a known key. |
| Each provider passes contract and live tests | **Not met.** Contract tests pass for all seven. Deepgram live text worked once in real use. The other providers have not been tried. |
| Files are probed, transcribed, saved, played and exported | **Partly.** Everything except a real transcription. |
| All three capture modes save recordings and transcripts | **Partly.** Recordings are saved. System audio gave a real live transcript. Microphone speech is pending. |
| Interim text appears and the last segment is kept | **Partly.** Automated tests, and one real Deepgram session. |
| Edits survive a restart and keep the original reply | **Met.** Automated, and in the development app. |
| Deleting removes only what was chosen | **Met.** |
| Records on in the tray, restores, stops, exits cleanly | **Partly.** Recording goes on while the window is closed (development app). Tray menu not clicked. |
| All tests pass; installer verified on clean virtual machines | **Partly.** Tests pass. No clean virtual machine. |
