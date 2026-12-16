"""How segments read as continuous text."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

SOURCE_LABELS = {"microphone": "Microphone", "system": "System audio"}


@dataclass(slots=True)
class Paragraph:
    """Consecutive segments from one speaker or source."""

    label: str | None
    start_ms: int | None
    texts: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(self.texts)


def speaker_label(segment: dict[str, Any]) -> str | None:
    return segment.get("speaker") or SOURCE_LABELS.get(segment.get("source") or "")


def paragraphs(segments: Iterable[dict[str, Any]]) -> list[Paragraph]:
    result: list[Paragraph] = []
    for segment in segments:
        text = segment["text"].strip()
        if not text:
            continue
        label = speaker_label(segment)
        if not result or result[-1].label != label:
            result.append(Paragraph(label, segment["start_ms"]))
        result[-1].texts.append(text)
    return result


def joined_text(segments: Iterable[dict[str, Any]]) -> str:
    return "\n\n".join(paragraph.text for paragraph in paragraphs(segments))
