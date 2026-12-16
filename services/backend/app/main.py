"""Starts the local service: configuration, storage, services and routes."""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler

import uvicorn
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api import capture as capture_api
from app.api import recordings as recordings_api
from app.api import settings as settings_api
from app.api import transcription as transcription_api
from app.api import transcripts as transcripts_api
from app.capture.devices import WindowsAudio
from app.core.auth import require_session_token
from app.core.config import RuntimeConfig
from app.core.credentials import CredentialStore
from app.core.database import connect, migrate
from app.core.errors import error_response, install_error_handlers
from app.media import remove_partial_copies
from app.providers import all_providers
from app.repositories import recordings as recordings_repo
from app.services.capture import CaptureService
from app.services.playback import PlaybackService
from app.services.transcription import TranscriptionService

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("trivim")
runtime = RuntimeConfig.from_environment()
runtime.data_dir.mkdir(parents=True, exist_ok=True)
for name in ("database", "media", "exports", "logs", "cache"):
    (runtime.data_dir / name).mkdir(parents=True, exist_ok=True)
file_handler = RotatingFileHandler(runtime.data_dir / "logs" / "trivim.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
logging.getLogger().addHandler(file_handler)
database_path = runtime.data_dir / "database" / "trivim.sqlite3"
db = connect(database_path)
migrate(db)
remove_partial_copies(runtime.data_dir / "media")
transcription = TranscriptionService(db, runtime.data_dir / "cache", CredentialStore(), all_providers())
transcription.recover()
capture = CaptureService(db, runtime.data_dir / "media", transcription, WindowsAudio)
playback = PlaybackService(runtime.data_dir / "cache")
auth = Depends(require_session_token(runtime.session_token))


@asynccontextmanager
async def lifespan(_: FastAPI):
    recovering = asyncio.create_task(capture.recover())
    yield
    await capture.close()
    recovering.cancel()  # Anything unfinished is picked up at the next start.
    await asyncio.wait([recovering])
    await transcription.close()
    db.close()


app = FastAPI(title="Trivim Local Service", version="1.0.0", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
install_error_handlers(app)


# CORS is added after this so that it stays outermost; otherwise the webview
# cannot read error responses produced here.
@app.middleware("http")
async def guard_request(request: Request, call_next):
    client = request.client.host if request.client else ""
    if client not in {"127.0.0.1", "::1", "testclient"}:
        return error_response(403, "LOOPBACK_ONLY", "Only this computer can use the local service.")
    try:
        return await call_next(request)
    except Exception:
        logger.exception("unhandled error")
        return error_response(500, "INTERNAL_ERROR", "Something went wrong in the local service. Details are in the log.")


allowed_origins = ["tauri://localhost", "http://tauri.localhost", "https://tauri.localhost"]
if os.environ.get("TRIVIM_DEV") == "1":
    allowed_origins.append("http://127.0.0.1:1420")
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Content-Type", "X-Trivim-Token"],
)


async def health():
    return {"status": "ready", "version": app.version}


async def list_devices() -> list[dict]:
    return await capture_api.list_devices(capture)


app.add_api_route("/health", health, dependencies=[auth])
for router in (
    recordings_api.create_router(db, runtime.data_dir / "media", playback),
    transcription_api.create_router(db, transcription),
    transcripts_api.create_router(db),
    settings_api.create_router(db, runtime.data_dir, database_path, app.version, transcription, list_devices),
):
    app.include_router(router, dependencies=[auth])
app.include_router(capture_api.create_router(capture, auth))
# These two cannot receive the token header and carry their own check.
app.include_router(recordings_api.create_playback_router(playback))
app.include_router(capture_api.create_events_router(capture, runtime.session_token, allowed_origins))


def _stop_when_parent_closes_stdin(server: uvicorn.Server) -> None:
    """The desktop shell holds our stdin open, so EOF means it exited, cleanly or not."""
    try:
        while sys.stdin.buffer.read(1):
            pass
    except (OSError, ValueError):
        pass
    server.should_exit = True


def main() -> None:
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=runtime.port, log_config=None, access_log=False, timeout_graceful_shutdown=2)
    )
    if os.environ.get("TRIVIM_EXIT_WITH_PARENT") == "1" and sys.stdin is not None:
        threading.Thread(target=_stop_when_parent_closes_stdin, args=(server,), daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
