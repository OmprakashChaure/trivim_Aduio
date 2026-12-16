"""Correcting, searching, exporting, playing and deleting."""
import io
import json

import pytest
from docx import Document

from app.core.credentials import MAX_PIECES, PIECE_CHARACTERS, CredentialStore, CredentialStoreError
from app.exports import ExportError, ExportOptions, export_transcript
from app.exports.pdf import render_pdf
from app.providers.base import Segment, TranscriptionResult
from app.repositories import recordings as recordings_repo
from app.repositories import transcriptions as jobs_repo
from app.repositories import transcripts as transcripts_repo
from test_api import _app
from test_library import client_for
from test_media_files import FFMPEG, PICTURE, TONE, make

HINDI, MARATHI = "नमस्ते, क्षत्रिय ज्ञान श्रद्धा।", "आपल्या प्रकल्पाची स्थिती काय आहे?"
SPOKEN = [Segment(HINDI, 0, 1500, "1"), Segment("Let's begin <now> & go.", 1500, 3000, "1"), Segment(MARATHI, 3_725_250, 3_727_000, "2")]
PLAIN = TranscriptionResult("First paragraph.\n\n100% done", ["en"])
TIMED = TranscriptionResult(" ".join(s.text for s in SPOKEN), ["hi", "mr"], SPOKEN)


@pytest.fixture
async def library(monkeypatch, tmp_path):
    main = _app(monkeypatch, tmp_path)

    def add(result, title="Weekly बैठक", recording_id="r1"):
        if recordings_repo.get_recording(main.db, recording_id) is None:
            media = main.runtime.data_dir / "media" / f"{recording_id}.mp3"
            media.write_bytes(bytes(range(256)) * 8)
            recordings_repo.create_recording(main.db, recording_id, title=title, source_type="file", status="imported", metadata={}, media_path=str(media), duration_ms=4000)
        jobs_repo.complete_job(main.db, jobs_repo.create_job(main.db, recording_id, "deepgram", "nova-3", None), result)
        return transcripts_repo.latest(main.db, recording_id)

    yield main, client_for(main), add
    main.db.close()


async def test_segment_edits_keep_the_original_and_can_be_undone(library):
    main, client, add = library
    transcript = add(TIMED)
    url = f"/api/v1/transcripts/{transcript['id']}"
    assert [(s["speaker"], s["start_ms"]) for s in transcript["segments"]] == [("Speaker 1", 0), ("Speaker 1", 1500), ("Speaker 2", 3_725_250)]
    edits = [{"id": s["id"], "text": s["text"]} for s in transcript["segments"]]
    edits[1]["text"] = "Let's start."
    saved = (await client.put(url, json={"revision": 1, "segments": edits})).json()
    assert saved["revision"] == 2 and saved["text"] == f"{HINDI} Let's start.\n\n{MARATHI}"
    stored = main.db.execute("SELECT raw_text FROM transcripts").fetchone()[0]
    assert stored == TIMED.text, "the provider's response is never overwritten"
    assert [tuple(row) for row in main.db.execute("SELECT text,edited_text FROM transcript_segments ORDER BY sequence")] == [
        (HINDI, None), ("Let's begin <now> & go.", "Let's start."), (MARATHI, None)]
    stale = await client.put(url, json={"revision": 1, "segments": edits})
    assert (stale.status_code, stale.json()["error"]["code"]) == (409, "TRANSCRIPT_CHANGED")
    assert [r["revision"] for r in (await client.get(f"{url}/revisions")).json()] == [1]
    restored = (await client.post(f"{url}/restore", json={"revision": 2, "restore": 1})).json()
    assert restored["revision"] == 3 and [s["text"] for s in restored["segments"]] == [s.text for s in SPOKEN]
    again = (await client.post(f"{url}/restore", json={"revision": 3, "restore": 2})).json()
    assert again["segments"][1]["text"] == "Let's start."
    assert (await client.post(f"{url}/restore", json={"revision": 4, "restore": 99})).status_code == 404


async def test_plain_text_edits_survive_a_restart(library, monkeypatch, tmp_path):
    main, client, add = library
    transcript = add(PLAIN)
    url = f"/api/v1/transcripts/{transcript['id']}"
    assert (await client.put(url, json={"revision": 1, "text": "x", "segments": [{"id": "unknown", "text": "x"}]})).status_code == 422
    assert (await client.put(url, json={"revision": 1, "text": "Corrected."})).json()["text"] == "Corrected."
    main.db.close()
    again = _app(monkeypatch, tmp_path)
    assert (await client_for(again).get(url)).json()["text"] == "Corrected."
    assert (await client_for(again).post(f"{url}/restore", json={"revision": 2, "restore": 1})).json()["text"] == PLAIN.text
    again.db.close()


async def test_search_finds_hindi_edits_and_literal_symbols(library):
    _, client, add = library
    add(TIMED)
    plain = add(PLAIN, "Budget", "r2")

    async def search(q):
        return (await client.get("/api/v1/transcripts/search", params={"q": q})).json()

    (hit,) = await search("ज्ञान")
    assert (hit["recording_id"], hit["title"], hit["start_ms"]) == ("r1", "Weekly बैठक", 0) and "ज्ञान" in hit["snippet"]
    assert (await search("स्थिती"))[0]["start_ms"] == 3_725_250
    assert [h["recording_id"] for h in await search("100% DONE")] == ["r2"] and await search("100_") == []
    await client.put(f"/api/v1/transcripts/{plain['id']}", json={"revision": 1, "text": "invoices"})
    assert await search("100%") == [] and len(await search("Invoice")) == 1


async def test_history_filters_and_sorting(library):
    _, client, add = library
    add(TIMED)
    add(PLAIN, "Budget", "r2")

    async def ids(**params):
        return [r["id"] for r in (await client.get("/api/v1/recordings", params=params)).json()]

    listed = (await client.get("/api/v1/recordings")).json()
    assert {(r["provider_key"], r["model"]) for r in listed} == {("deepgram", "nova-3")}
    assert await ids(sort="title") == ["r2", "r1"] and await ids(sort="oldest") == ["r1", "r2"]
    assert await ids(provider="openai") == [] and len(await ids(provider="deepgram", since="2020-01-01")) == 2
    assert await ids(since="2999-01-01") == []


async def test_delete_transcript_audio_or_both(library):
    main, client, add = library
    add(TIMED)
    second = add(PLAIN)
    detail = (await client.get("/api/v1/recordings/r1")).json()
    assert [t["id"] for t in detail["transcripts"]][0] == second["id"] and len(detail["transcripts"]) == 2
    assert (await client.delete(f"/api/v1/transcripts/{second['id']}")).status_code == 204
    detail = (await client.get("/api/v1/recordings/r1")).json()
    assert detail["status"] == "transcribed" and detail["transcript"]["segments"]
    assert (await client.delete("/api/v1/recordings/r1/media")).status_code == 204
    detail = (await client.get("/api/v1/recordings/r1")).json()
    assert detail["transcript"] and detail["media_available"] is False and list((main.runtime.data_dir / "media").iterdir()) == []
    refused = await client.post("/api/v1/recordings/r1/transcribe", json={"provider": "openai", "upload_confirmed": True})
    assert refused.json()["error"]["code"] in ("MEDIA_DELETED", "PROVIDER_NOT_CONFIGURED")
    await client.delete(f"/api/v1/transcripts/{detail['transcript']['id']}")
    assert (await client.get("/api/v1/recordings/r1")).json()["status"] == "imported"
    assert main.db.execute("SELECT (SELECT COUNT(*) FROM transcript_segments)+(SELECT COUNT(*) FROM speakers)").fetchone()[0] == 0


async def test_exports(library, tmp_path):
    _, client, add = library
    timed, plain = add(TIMED), add(PLAIN, "Budget", "r2")

    async def export(transcript, kind, **options):
        path = tmp_path / f"{transcript['recording_id']} बैठक.{kind}"
        response = await client.post(f"/api/v1/transcripts/{transcript['id']}/export", json={"format": kind, "path": str(path), **options})
        return response, path

    response, path = await export(timed, "srt")
    assert response.json() == {"path": str(path), "omitted_segments": 0}
    assert path.read_text(encoding="utf-8") == (
        f"1\n00:00:00,000 --> 00:00:01,500\nSpeaker 1: {HINDI}\n\n2\n00:00:01,500 --> 00:00:03,000\nSpeaker 1: Let's begin <now> & go.\n\n"
        f"3\n01:02:05,250 --> 01:02:07,000\nSpeaker 2: {MARATHI}\n")
    _, path = await export(timed, "vtt", speakers=False)
    assert path.read_text(encoding="utf-8").startswith(f"WEBVTT\n\n00:00:00.000 --> 00:00:01.500\n{HINDI}\n\n") and "&lt;now&gt; &amp; go." in path.read_text(encoding="utf-8")
    _, path = await export(timed, "txt", timestamps=True)
    text = path.read_bytes().decode("utf-8-sig")
    assert "[1:02:05] Speaker 2\r\n" + MARATHI in text and text.startswith("Weekly बैठक\r\n")
    _, path = await export(timed, "docx")
    paragraphs = [p.text for p in Document(io.BytesIO(path.read_bytes())).paragraphs]
    assert paragraphs[0] == "Weekly बैठक" and f"Speaker 2\n{MARATHI}" in paragraphs
    _, path = await export(plain, "pdf")
    assert path.read_bytes().startswith(b"%PDF-")
    response, path = await export(plain, "srt")
    assert response.json()["error"]["code"] == "EXPORT_NEEDS_TIMESTAMPS" and not path.exists()
    bad = await client.post(f"/api/v1/transcripts/{plain['id']}/export", json={"format": "txt", "path": str(tmp_path / "a.exe")})
    assert bad.json()["error"]["code"] == "EXPORT_PATH_INVALID"


def test_export_reports_untimed_segments_and_never_leaves_half_a_file(tmp_path, monkeypatch):
    recording = {"title": "T", "created_at": "2026-12-16T10:00:00+00:00", "source_type": "file", "duration_ms": 1000}
    segment = {"id": "a", "text": "a", "speaker": None, "source": None, "start_ms": 0, "end_ms": 500}
    transcript = {"model": None, "text": "a b", "segments": [segment, segment | {"start_ms": None, "end_ms": None}]}
    target = tmp_path / "a.srt"
    assert export_transcript(recording, transcript, "srt", target, ExportOptions()) == 1
    before = target.read_bytes()

    def full(*_):
        raise OSError(28, "No space left")

    monkeypatch.setattr("pathlib.Path.replace", full)
    with pytest.raises(ExportError) as error:
        export_transcript(recording, transcript, "srt", target, ExportOptions())
    assert error.value.code == "DISK_FULL" and target.read_bytes() == before and list(tmp_path.iterdir()) == [target]


def test_pdf_says_which_characters_it_cannot_show():
    content, missing = render_pdf("Title", "", [("Speaker 1", f"{HINDI} {MARATHI}")])
    assert missing == [] and len(content) > 5000
    assert render_pdf("Title", "", [("", "fine \U00012000")])[1] == ["\U00012000"]


async def test_player_gets_ranges_through_a_ticket_only(library):
    _, client, add = library
    add(PLAIN)
    path = (await client.post("/api/v1/recordings/r1/playback")).json()["path"]
    client.headers.pop("X-Trivim-Token")
    part = await client.get(path, headers={"Range": "bytes=256-511"})
    assert (part.status_code, part.headers["content-type"], part.content) == (206, "audio/mpeg", bytes(range(256)))
    assert (await client.get("/playback/guess")).status_code == 404
    assert (await client.post("/api/v1/recordings/r1/playback")).status_code == 401


@pytest.mark.skipif(not FFMPEG.is_file(), reason="run scripts/fetch-ffmpeg.ps1 first")
async def test_player_fallback_copy_is_converted_and_removed_with_the_recording(library, tmp_path):
    main, client, _ = library
    source = make(tmp_path / "clip.mov", *TONE, *PICTURE, "-c:v", "mpeg4")
    recording_id = (await client.post("/api/v1/recordings/import", json={"path": str(source)})).json()["recording_id"]
    path = (await client.post(f"/api/v1/recordings/{recording_id}/playback", params={"converted": True})).json()["path"]
    assert (await client.get(path)).headers["content-type"] == "audio/mpeg"
    assert (await client.delete(f"/api/v1/recordings/{recording_id}")).status_code == 204
    assert (await client.get(path)).status_code == 404 and list((main.runtime.data_dir / "cache").iterdir()) == []


def test_long_secrets_fit_in_the_windows_vault():
    store = CredentialStore("Trivim test long secrets")
    secret = json.dumps({"private_key": "k" * 2 * PIECE_CHARACTERS})
    try:
        store.set("google", secret)
        assert store.get("google") == secret
        store.set("google", "s" * PIECE_CHARACTERS)
        assert store.get("google") == "s" * PIECE_CHARACTERS
        store.set("google", "short")
        assert store.get("google") == "short"
        with pytest.raises(CredentialStoreError):
            store.set("google", "x" * (MAX_PIECES * PIECE_CHARACTERS + 1))
    finally:
        store.delete("google")
    assert store.get("google") is None
