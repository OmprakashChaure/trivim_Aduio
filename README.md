# Trivim

A Windows desktop app that records or imports audio and turns it into text. Recordings, transcripts, settings and history stay on the computer. Audio is sent only to the speech-to-text provider the user chooses, and only after they confirm.

## For users

- [Installing Trivim](docs/user/installation.md)
- [Using Trivim](docs/user/user-guide.md)
- [Setting up a provider](docs/user/provider-setup.md)

## Status

Deepgram live text has worked with real speech. File transcription and the other providers have not been proven yet. See the [test report](docs/test-report.md), [requirements status](docs/traceability.md) and [known limitations](docs/known-limitations.md).

## For developers

The desktop shell is Tauri 2 with React and TypeScript (`apps/desktop`). It starts a local Python and FastAPI service (`services/backend`) that listens on 127.0.0.1 only and requires a token made at each launch.

Needs Windows 10 or 11 x64, Node.js with pnpm, Rust (MSVC), and Python 3.11 or newer.

```powershell
# Once
powershell -File scripts/fetch-ffmpeg.ps1
python -m venv services/backend/.venv
services/backend/.venv/Scripts/python -m pip install -e "services/backend[dev]"
cd apps/desktop; pnpm install --frozen-lockfile

# Tests
cd services/backend; .venv/Scripts/python -m pytest
cd apps/desktop; pnpm typecheck; pnpm test

# release/Trivim_Setup.exe
powershell -File scripts/build-installer.ps1
```

If PowerShell refuses to run scripts, your execution policy blocks them. `Set-ExecutionPolicy -Scope Process RemoteSigned` allows local scripts for that window only.

If `pnpm test` reports "failed to find the current suite", the terminal opened the folder as `c:\`. Change to the same folder with a capital `C:\` and run it again.

## Documents

- Specifications: `docs/requirements/`
- Requirements, code and evidence: `docs/traceability.md`
- Decisions and differences from the specifications: `docs/decisions/`
- Provider facts and sources: `docs/providers/`
