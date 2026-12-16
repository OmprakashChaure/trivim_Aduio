"""PDF layout with fonts that can shape Hindi and Marathi."""
from __future__ import annotations

import logging
import os
from pathlib import Path

from fontTools.ttLib import TTCollection
from fpdf import FPDF

logging.getLogger("fontTools").setLevel(logging.ERROR)  # Reports every font table it skips.

# Nirmala UI ships with Windows 10 and 11 and holds both Latin and Indian scripts.
# The others fill in further alphabets. Each is used only if this computer has it.
REGULAR_FONTS = [("Nirmala.ttf", "Nirmala.ttc"), ("segoeui.ttf",), ("malgun.ttf",), ("msyh.ttc",), ("YuGothR.ttc",)]
BOLD_FONTS = [("NirmalaB.ttf", "Nirmala.ttc"), ("segoeuib.ttf",), ("malgunbd.ttf",), ("msyhbd.ttc",), ("YuGothB.ttc",)]


def _face(path: Path, bold: bool) -> int:
    """Find the wanted weight inside a font collection."""
    if path.suffix.lower() != ".ttc":
        return 0
    with TTCollection(path, lazy=True) as collection:
        for index, font in enumerate(collection.fonts):
            if (font["OS/2"].usWeightClass >= 600) == bold:
                return index
    return 0


def _add_fonts(pdf: FPDF) -> None:
    folder = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Fonts"
    for bold, fonts in ((False, REGULAR_FONTS), (True, BOLD_FONTS)):
        for index, names in enumerate(fonts):
            path = next((folder / name for name in names if (folder / name).is_file()), None)
            if path:
                pdf.add_font(f"font{index}", "B" if bold else "", path, collection_font_number=_face(path, bold))


def render_pdf(title: str, details: str, blocks: list[tuple[str, str]]) -> tuple[bytes, list[str]]:
    """Return the document and any characters that none of the fonts can show."""
    pdf = FPDF(format="A4")
    pdf.set_margins(20, 20)
    pdf.set_auto_page_break(True, 20)
    _add_fonts(pdf)
    families = sorted({key.rstrip("B") for key in pdf.fonts})
    if not families:
        return b"", ["?"]
    known = set().union(*(pdf.fonts[family].cmap for family in families))
    written = title + details + "".join(heading + text for heading, text in blocks)
    missing = sorted({c for c in written if c.isprintable() and not c.isspace() and ord(c) not in known})
    if missing:
        return b"", missing
    pdf.set_fallback_fonts(families[1:], exact_match=False)
    pdf.set_text_shaping(True)
    pdf.set_title(title)
    pdf.add_page()

    def write(text: str, size: int, style: str = "", gap: float = 0) -> None:
        pdf.set_font(families[0], style, size)
        pdf.multi_cell(0, size * 0.55, text, align="L", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(gap)

    write(title, 18, "B", 1)
    write(details, 9, gap=5)
    for heading, text in blocks:
        if heading:
            write(heading, 10, "B")
        write(text, 11, gap=3)
    return bytes(pdf.output()), []
