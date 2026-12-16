# Implementation plan and architecture decisions

## Current verification status (2026-12-16)

All phases are implemented. Phases 3, 4, 6, 7, 8 and 9 have not passed their gates: they need a real transcription, live text from a real provider, speech through the microphone, Windows 11 and a clean computer. Details are in `docs/test-report.md`, `docs/traceability.md` and `docs/known-limitations.md`.

## Selected architecture

- Desktop shell: Tauri 2, React, TypeScript, Vite.
- Local service: Python 3, FastAPI, async HTTP/provider clients, packaged as a Windows x64 sidecar.
- Persistence: SQLite with ordered SQL migrations, WAL, and foreign keys.
- Media: FFmpeg/ffprobe invoked by argument arrays, bundled only after licensing/notice review.
- Audio: WASAPI capture inside the local service (see `design-decisions.md`, 2); microphone and loopback tracks remain separate in combined mode.
- Credentials: Windows Credential Manager through a tested OS-vault integration; never SQLite/config/frontend storage.
- Installer: Tauri-supported NSIS target; final artifact `Trivim_Setup.exe`.
- Local API: random loopback port, bind `127.0.0.1`, per-launch token, authenticated routes and WebSocket.

## Decisions

1. Preserve the mandated stack and module boundaries; no replacement is justified by current evidence.
2. Providers remain independently selectable only after official documentation verification, adapter tests, and real opt-in integration validation. No unverified capabilities are claimed.
3. Windows-only capture and credential behavior must be verified on Windows. This host is Windows 10 x64, build 19045; Windows 11 and clean-VM checks still require separate validation environments.
4. Packaging depends on a reproducible Rust/Cargo, JavaScript, Python, NSIS and FFmpeg toolchain. Packaging and redistribution licensing remain release gates.

## Build and verification commands

See `README.md`.

## Phase gates

0. Repository, dependency choices, developer setup, traceability, and architecture plan documented.
1. Tauri launches; backend is authenticated and loopback-only; child lifecycle and tray behavior verified.
2. SQLite migrations, local storage, FFmpeg probing/import, restart/history verified.
3. Verified OpenAI file adapter and OS vault; credential test, end-to-end transcription, secret scan.
4. Deepgram, Google Cloud, AssemblyAI independently verified and tested.
5. Editor/revisions, search, playback, all exports including Hindi/Marathi.
6. Microphone streaming, bounded pipeline, persisted audio, final segment integrity.
7. WASAPI loopback and combined tracks, disconnect/finalization behavior.
8. Remaining providers verified or explicitly unavailable; no fake options.
9. Security/hardening, reproducible installer/uninstaller, clean VM and release acceptance.
