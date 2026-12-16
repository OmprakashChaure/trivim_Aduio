"""Library behaviour: restart recovery, filters, deletion, settings and errors."""
import errno
import sqlite3
import subprocess
import sys
import os
import socket
import time
from pathlib import Path

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app import media
from app.api import recordings as recordings_api
from app.media import MediaInfo, MediaValidationError
from test_api import _app

HEADERS = {"X-Trivim-Token": "b" * 48}


def client_for(main):
    return AsyncClient(transport=ASGITransport(app=main.app, raise_app_exceptions=False), base_url="http://127.0.0.1", headers=HEADERS)


async def add(client, main, monkeypatch, path, content=b"audio"):
    path.write_bytes(content)
    monkeypatch.setattr(recordings_api, "probe_media", lambda _: MediaInfo(60_000, "mp3", 2, 44100))
    response = await client.post("/api/v1/recordings/import", json={"path": str(path)})
    assert response.status_code == 200, response.text
    return response.json()["recording_id"]


async def test_history_survives_a_restart(monkeypatch, tmp_path):
    main = _app(monkeypatch, tmp_path)
    async with client_for(main) as client:
        recording_id = await add(client, main, monkeypatch, tmp_path / "meeting.mp3")
    leftover = tmp_path / "Trivim" / "media" / "interrupted.mp3.partial"
    leftover.write_bytes(b"half a file")
    main.db.close()

    main = _app(monkeypatch, tmp_path)
    async with client_for(main) as client:
        assert [r["id"] for r in (await client.get("/api/v1/recordings")).json()] == [recording_id]
        detail = (await client.get(f"/api/v1/recordings/{recording_id}")).json()
        summary = (await client.get("/api/v1/recordings/summary")).json()
    assert detail["media_available"] is True
    assert detail["metadata"] == {"audio_codec": "mp3", "channels": 2, "sample_rate": 44100}
    assert summary == {"recordings": 1, "duration_ms": 60_000}
    assert not leftover.exists()
    main.db.close()


async def test_search_treats_wildcards_as_text(monkeypatch, tmp_path):
    main = _app(monkeypatch, tmp_path)
    async with client_for(main) as client:
        await add(client, main, monkeypatch, tmp_path / "100% done.mp3")
        await add(client, main, monkeypatch, tmp_path / "बैठक.mp3")

        async def titles(**params):
            return [r["title"] for r in (await client.get("/api/v1/recordings", params=params)).json()]

        assert await titles(q="%") == ["100% done"]
        assert await titles(q="बैठक") == ["बैठक"]
        assert await titles(source="microphone") == []
        assert len(await titles(limit=1)) == 1
        assert (await client.get("/api/v1/recordings", params={"source": "nope"})).status_code == 422
    main.db.close()


async def test_delete_removes_only_the_chosen_recording(monkeypatch, tmp_path):
    main = _app(monkeypatch, tmp_path)
    async with client_for(main) as client:
        first = await add(client, main, monkeypatch, tmp_path / "first.mp3")
        second = await add(client, main, monkeypatch, tmp_path / "second.mp3")
        assert (await client.delete(f"/api/v1/recordings/{first}")).status_code == 204
        assert (await client.get(f"/api/v1/recordings/{first}")).status_code == 404
        assert (await client.get(f"/api/v1/recordings/{second}")).json()["media_available"] is True
    assert [p.stem for p in (tmp_path / "Trivim" / "media").iterdir()] == [second]
    assert (tmp_path / "first.mp3").exists(), "the user's original file must not be touched"
    main.db.close()


async def test_delete_refuses_paths_outside_the_library(monkeypatch, tmp_path):
    main = _app(monkeypatch, tmp_path)
    outside = tmp_path / "keep.txt"
    outside.write_text("keep")
    async with client_for(main) as client:
        recording_id = await add(client, main, monkeypatch, tmp_path / "a.mp3")
        main.db.execute("UPDATE recordings SET media_path = ?", (str(tmp_path / "Trivim" / "media" / ".." / ".." / "keep.txt"),))
        main.db.commit()
        response = await client.delete(f"/api/v1/recordings/{recording_id}")
        assert response.status_code == 409
        assert (await client.get(f"/api/v1/recordings/{recording_id}")).status_code == 200
    assert outside.read_text() == "keep"
    main.db.close()


async def test_locked_media_keeps_the_library_entry(monkeypatch, tmp_path):
    main = _app(monkeypatch, tmp_path)
    async with client_for(main) as client:
        recording_id = await add(client, main, monkeypatch, tmp_path / "a.mp3")
        with open(tmp_path / "Trivim" / "media" / f"{recording_id}.mp3", "rb"):
            response = await client.delete(f"/api/v1/recordings/{recording_id}")
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "MEDIA_IN_USE"
        assert (await client.delete(f"/api/v1/recordings/{recording_id}")).status_code == 204
    main.db.close()


async def test_settings_round_trip_and_reject_unknown_keys(monkeypatch, tmp_path):
    main = _app(monkeypatch, tmp_path)
    async with client_for(main) as client:
        assert (await client.get("/api/v1/settings")).json() == {"close_to_tray": True, "microphone": None, "output_device": None}
        assert (await client.put("/api/v1/settings", json={"close_to_tray": False})).status_code == 200
        assert (await client.get("/api/v1/settings")).json() == {"close_to_tray": False, "microphone": None, "output_device": None}
        assert (await client.put("/api/v1/settings", json={"api_key": "secret"})).status_code == 422
    main.db.close()


async def test_errors_use_the_shared_envelope_and_stay_readable_by_the_webview(monkeypatch, tmp_path):
    main = _app(monkeypatch, tmp_path)

    def explode(*_, **__):
        raise RuntimeError("internal detail")

    monkeypatch.setattr(main.recordings_repo, "list_recordings", explode)
    async with client_for(main) as client:
        response = await client.get("/api/v1/recordings", headers={"Origin": "http://127.0.0.1:1420"})
    assert response.status_code == 500
    assert response.headers["access-control-allow-origin"] == "http://127.0.0.1:1420"
    assert set(response.json()["error"]) == {"code", "message", "retryable", "correlation_id", "details"}
    assert "internal detail" not in response.text
    main.db.close()


async def test_non_loopback_clients_are_refused(monkeypatch, tmp_path):
    main = _app(monkeypatch, tmp_path)
    transport = ASGITransport(app=main.app, client=("192.168.1.20", 5000))
    async with AsyncClient(transport=transport, base_url="http://127.0.0.1", headers=HEADERS) as client:
        assert (await client.get("/health")).status_code == 403
    main.db.close()


def test_full_disk_is_reported_and_leaves_nothing_behind(monkeypatch, tmp_path):
    source = tmp_path / "a.mp3"
    source.write_bytes(b"audio")

    def full(_, destination):
        Path(destination).write_bytes(b"au")
        raise OSError(errno.ENOSPC, "No space left")

    monkeypatch.setattr(media.shutil, "copyfile", full)
    with pytest.raises(MediaValidationError) as error:
        media.copy_to_library(source, tmp_path / "library", "id")
    assert error.value.code == "DISK_FULL"
    assert list((tmp_path / "library").iterdir()) == []


def test_database_from_the_first_release_is_upgraded(tmp_path):
    from app.core.database import connect, migrate

    connection = connect(tmp_path / "old.sqlite3")
    migrations = Path(media.__file__).parent / "database" / "migrations"
    connection.executescript((migrations / "001_initial.sql").read_text(encoding="utf-8"))
    migrate(connection)
    tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"recording_tracks", "speakers", "provider_configs"} <= tables
    connection.close()


def test_service_exits_when_the_desktop_shell_goes_away(tmp_path):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = os.environ | {
        "TRIVIM_PORT": str(port), "TRIVIM_SESSION_TOKEN": "c" * 48,
        "TRIVIM_DATA_DIR": str(tmp_path / "data"), "TRIVIM_EXIT_WITH_PARENT": "1",
    }
    process = subprocess.Popen([sys.executable, "-m", "app.main"], cwd=Path(media.__file__).parents[1], env=env, stdin=subprocess.PIPE)
    try:
        for _ in range(100):
            try:
                if httpx.get(f"http://127.0.0.1:{port}/health", headers={"X-Trivim-Token": "c" * 48}).status_code == 200:
                    break
            except httpx.TransportError:
                time.sleep(0.1)
        else:
            pytest.fail("service did not start")
        process.stdin.close()
        assert process.wait(timeout=10) == 0
    finally:
        process.kill()
    with sqlite3.connect(tmp_path / "data" / "database" / "trivim.sqlite3") as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
