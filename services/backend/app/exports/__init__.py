"""Turns a saved transcript into TXT, DOCX, PDF, SRT or VTT."""
from __future__ import annotations

import errno
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import uuid4

from docx import Document

from app.domain.transcripts import paragraphs, speaker_label
from app.exports.pdf import render_pdf


class ExportError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(code)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class ExportOptions:
    timestamps: bool = False
    speakers: bool = True


@dataclass(frozen=True, slots=True)
class Block:
    """A paragraph of the readable formats."""

    heading: str
    text: str


def clock(ms: int) -> str:
    hours, rest = divmod(ms // 1000, 3600)
    return f"{hours}:{rest // 60:02}:{rest % 60:02}" if hours else f"{rest // 60}:{rest % 60:02}"


def _details(recording: dict[str, Any], transcript: dict[str, Any]) -> list[str]:
    created = datetime.fromisoformat(recording["created_at"]).astimezone()
    lines = [f"Recorded {created.day} {created:%B %Y, %H:%M}" if recording["source_type"] != "file" else f"Added {created.day} {created:%B %Y, %H:%M}"]
    if recording["duration_ms"]:
        lines.append(f"Length {clock(recording['duration_ms'])}")
    if transcript["model"]:
        lines.append(f"Transcribed with {transcript['model']}")
    return lines


def _blocks(transcript: dict[str, Any], options: ExportOptions) -> list[Block]:
    segments = transcript["segments"]
    if not segments:
        return [Block("", part.strip()) for part in re.split(r"\n\s*\n", transcript["text"]) if part.strip()]
    if options.timestamps:
        pieces = [(speaker_label(s), s["start_ms"], s["text"].strip()) for s in segments if s["text"].strip()]
    else:
        pieces = [(p.label, None, p.text) for p in paragraphs(segments)]
    blocks = []
    for label, start, text in pieces:
        heading = " ".join(filter(None, (f"[{clock(start)}]" if start is not None else "", label if options.speakers else "")))
        blocks.append(Block(heading, text))
    return blocks


def _txt(recording: dict[str, Any], transcript: dict[str, Any], options: ExportOptions) -> bytes:
    body = "\n\n".join(f"{b.heading}\n{b.text}" if b.heading else b.text for b in _blocks(transcript, options))
    text = "\n".join([recording["title"], *_details(recording, transcript), "", body, ""])
    # The mark lets older Windows programs recognise Hindi and Marathi text.
    return text.replace("\n", "\r\n").encode("utf-8-sig")


def _docx(recording: dict[str, Any], transcript: dict[str, Any], options: ExportOptions) -> bytes:
    document = Document()
    document.core_properties.title = recording["title"]
    document.core_properties.author = ""
    document.add_heading(_xml_safe(recording["title"]), 0)
    document.add_paragraph(" · ".join(_details(recording, transcript)))
    for block in _blocks(transcript, options):
        paragraph = document.add_paragraph()
        if block.heading:
            paragraph.add_run(block.heading).bold = True
            paragraph.add_run().add_break()
        paragraph.add_run(_xml_safe(block.text))
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def _xml_safe(text: str) -> str:
    """Word files cannot hold control characters."""
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]", "", text)


def _pdf(recording: dict[str, Any], transcript: dict[str, Any], options: ExportOptions) -> bytes:
    content, missing = render_pdf(recording["title"], " · ".join(_details(recording, transcript)), [(b.heading, b.text) for b in _blocks(transcript, options)])
    if missing:
        raise ExportError("PDF_UNSUPPORTED_TEXT", f"The fonts on this computer cannot show some characters in this transcript ({' '.join(missing[:5])}). Export it as DOCX or TXT instead.")
    return content


def timed_segments(transcript: dict[str, Any]) -> list[dict[str, Any]]:
    return [s for s in transcript["segments"] if s["text"].strip() and s["start_ms"] is not None and s["end_ms"] is not None and s["end_ms"] > s["start_ms"]]


def _cue_time(ms: int, separator: str) -> str:
    return f"{ms // 3_600_000:02}:{ms // 60_000 % 60:02}:{ms // 1000 % 60:02}{separator}{ms % 1000:03}"


def _cue_text(segment: dict[str, Any], options: ExportOptions) -> str:
    label = speaker_label(segment) if options.speakers else None
    text = " ".join(segment["text"].split())  # A blank line would end the cue early.
    return f"{label}: {text}" if label else text


def _srt(_: dict[str, Any], transcript: dict[str, Any], options: ExportOptions) -> bytes:
    cues = [
        f"{number}\n{_cue_time(s['start_ms'], ',')} --> {_cue_time(s['end_ms'], ',')}\n{_cue_text(s, options)}\n"
        for number, s in enumerate(timed_segments(transcript), 1)
    ]
    return "\n".join(cues).encode("utf-8")


def _vtt(_: dict[str, Any], transcript: dict[str, Any], options: ExportOptions) -> bytes:
    def escape(text: str) -> str:
        return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    cues = [f"{_cue_time(s['start_ms'], '.')} --> {_cue_time(s['end_ms'], '.')}\n{escape(_cue_text(s, options))}\n" for s in timed_segments(transcript)]
    return "\n".join(["WEBVTT\n", *cues]).encode("utf-8")


FORMATS: dict[str, Callable[[dict[str, Any], dict[str, Any], ExportOptions], bytes]] = {
    "txt": _txt, "docx": _docx, "pdf": _pdf, "srt": _srt, "vtt": _vtt,
}


def export_transcript(recording: dict[str, Any], transcript: dict[str, Any], kind: str, destination: Path, options: ExportOptions) -> int:
    """Write the file and return how many segments were left out for having no times."""
    omitted = 0
    if kind in ("srt", "vtt"):
        timed = len(timed_segments(transcript))
        if not timed:
            raise ExportError("EXPORT_NEEDS_TIMESTAMPS", "Subtitles need timestamps, and this transcript has none. Choose TXT, DOCX or PDF.")
        omitted = sum(1 for s in transcript["segments"] if s["text"].strip()) - timed
    if destination.suffix.lower() != f".{kind}" or not destination.is_absolute() or not destination.parent.is_dir():
        raise ExportError("EXPORT_PATH_INVALID", f"Choose an existing folder and a file name ending in .{kind}.")
    content = FORMATS[kind](recording, transcript, options)
    # Written beside the target and then swapped in, so a failure cannot leave half a file.
    partial = destination.with_name(f".trivim-{uuid4().hex}.partial")
    try:
        partial.write_bytes(content)
        partial.replace(destination)
    except OSError as error:
        partial.unlink(missing_ok=True)
        if error.errno == errno.ENOSPC or getattr(error, "winerror", None) == 112:
            raise ExportError("DISK_FULL", f"There is not enough free space in {destination.parent}.") from None
        raise ExportError("EXPORT_FAILED", f"{destination.name} could not be written. Close it if it is open in another program, or choose another folder.") from None
    return omitted
