"""Settings and diagnostics endpoints."""
from __future__ import annotations

import json
import shutil
import sqlite3
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.core.credentials import CredentialStoreError
from app.media import ffprobe_version
from app.services.transcription import TranscriptionService


class Settings(BaseModel, extra="forbid"):
    close_to_tray: bool = True
    # Windows device names. None follows the Windows default.
    microphone: str | None = Field(None, max_length=300)
    output_device: str | None = Field(None, max_length=300)


def create_router(
    db: sqlite3.Connection, data_dir: Path, database_path: Path, version: str, transcription: TranscriptionService,
    list_devices: Callable[[], Awaitable[list[dict]]],
) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    @router.get("/settings")
    async def get_settings() -> Settings:
        rows = db.execute("SELECT key,value_json FROM app_settings").fetchall()
        return Settings(**{row["key"]: json.loads(row["value_json"]) for row in rows if row["key"] in Settings.model_fields})

    @router.put("/settings")
    async def put_settings(settings: Settings) -> Settings:
        now = datetime.now(UTC).isoformat()
        with db:
            db.executemany(
                "INSERT INTO app_settings(key,value_json,updated_at) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                [(key, json.dumps(value), now) for key, value in settings.model_dump().items()],
            )
        return settings

    def configured_providers() -> list[str] | None:
        try:
            return [p.name for p in transcription.providers.values() if transcription.credentials.exists(p.key)]
        except CredentialStoreError:
            return None

    @router.get("/diagnostics")
    async def diagnostics():
        devices = await list_devices()
        return {
            "version": version,
            "sqlite_version": sqlite3.sqlite_version,
            "schema_version": db.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0],
            "ffprobe_version": await run_in_threadpool(ffprobe_version),
            "data_dir": str(data_dir.resolve()),
            "database_path": str(database_path.resolve()),
            "logs_dir": str((data_dir / "logs").resolve()),
            "free_bytes": shutil.disk_usage(data_dir).free,
            "microphones": sum(d["source"] == "microphone" for d in devices),
            "output_devices": sum(d["source"] == "system" for d in devices),
            "configured_providers": await run_in_threadpool(configured_providers),
        }

    return router
