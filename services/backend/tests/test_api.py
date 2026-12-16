import importlib
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from app.api import recordings as recordings_api
from app.media import MediaInfo, MediaValidationError


def _app(monkeypatch, tmp_path):
    monkeypatch.setenv("TRIVIM_PORT", "56789")
    monkeypatch.setenv("TRIVIM_SESSION_TOKEN", "b" * 48)
    monkeypatch.setenv("TRIVIM_DATA_DIR", str(tmp_path / "Trivim"))
    monkeypatch.setenv("TRIVIM_DEV", "1")
    import app.main as main

    importlib.reload(main)
    return main


@pytest.mark.asyncio
async def test_recording_api_requires_session_token(monkeypatch, tmp_path):
    main = _app(monkeypatch, tmp_path)
    async with AsyncClient(transport=ASGITransport(app=main.app), base_url="http://127.0.0.1") as client:
        assert (await client.get("/api/v1/recordings")).status_code == 401
        response = await client.get("/api/v1/recordings", headers={"X-Trivim-Token": "b" * 48})
        assert response.status_code == 200
        assert response.json() == []
        preflight = await client.options(
            "/health",
            headers={
                "Origin": "http://127.0.0.1:1420",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "x-trivim-token",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == "http://127.0.0.1:1420"
    main.db.close()


@pytest.mark.asyncio
async def test_media_import_probes_and_copies_into_managed_storage(monkeypatch, tmp_path):
    main = _app(monkeypatch, tmp_path)
    media = tmp_path / "sample.wav"
    media.write_bytes(b"valid media bytes for mocked probe")
    monkeypatch.setattr(recordings_api, "probe_media", lambda _: MediaInfo(1250, "pcm_s16le", 1, 16000))
    async with AsyncClient(transport=ASGITransport(app=main.app), base_url="http://127.0.0.1") as client:
        response = await client.post("/api/v1/recordings/import", headers={"X-Trivim-Token": "b" * 48}, json={"path": str(media)})
    assert response.status_code == 200
    assert response.json()["status"] == "imported"
    assert response.json()["duration_ms"] == 1250
    row = main.db.execute("SELECT original_filename,media_path,duration_ms,status,metadata_json FROM recordings").fetchone()
    assert row[0] == "sample.wav"
    assert Path(row[1]).read_bytes() == media.read_bytes()
    assert tuple(row)[2:4] == (1250, "imported")
    assert '"audio_codec": "pcm_s16le"' in row[4]
    main.db.close()


@pytest.mark.asyncio
async def test_media_import_does_not_persist_if_ffprobe_is_missing(monkeypatch, tmp_path):
    main = _app(monkeypatch, tmp_path)
    media = tmp_path / "sample.wav"
    media.write_bytes(b"file")

    def unavailable(_):
        raise MediaValidationError("FFPROBE_UNAVAILABLE", "Media validation is unavailable.")

    monkeypatch.setattr(recordings_api, "probe_media", unavailable)
    async with AsyncClient(transport=ASGITransport(app=main.app), base_url="http://127.0.0.1") as client:
        response = await client.post("/api/v1/recordings/import", headers={"X-Trivim-Token": "b" * 48}, json={"path": str(media)})
    assert response.status_code == 503
    assert main.db.execute("SELECT COUNT(*) FROM recordings").fetchone()[0] == 0
    main.db.close()
