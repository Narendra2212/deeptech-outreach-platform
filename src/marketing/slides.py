"""Drawing carousel slides.

Ported from VyomQuant Growth OS (``carousel.py``, and the slide kinds and themes
of ``carouselhtml.py`` and ``looks.py``). Slides are drawn when they are asked
for: the text and the theme are what is approved and kept, and the same text
always gives the same picture.
"""

from __future__ import annotations

import io
import re
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

#: 4:5, the tallest shape Instagram's feed shows whole. It also reads well on LinkedIn.
SIZE = (1080, 1350)
MARGIN = 96
WIDTH = SIZE[0] - 2 * MARGIN
_FOOT = SIZE[1] - MARGIN - 70

#: background, text, accent, muted
THEMES: dict[str, tuple[str, str, str, str]] = {
    "signal": ("#0B111B", "#FFFFFF", "#2DD4BF", "#93A1B5"),
    "midnight": ("#0A1628", "#FFFFFF", "#4F8CFF", "#9AA4C0"),
    "clean": ("#F5F7FB", "#0F172A", "#2459E0", "#5B6478"),
    "sunset": ("#17120F", "#FFF7ED", "#F97316", "#B8A798"),
}


class SlideError(ValueError):
    """The slides cannot be drawn as they are."""


@lru_cache(maxsize=2)
def _font_file(bold: bool) -> str:
    """DejaVu, which has the rupee sign, or the Vera fonts that come with ReportLab."""
    import reportlab

    for folder, plain, heavy in (
        (Path("/usr/share/fonts/truetype/dejavu"), "DejaVuSans.ttf", "DejaVuSans-Bold.ttf"),
        (Path(reportlab.__file__).parent / "fonts", "Vera.ttf", "VeraBd.ttf"),
    ):
        path = folder / (heavy if bold else plain)
        if path.is_file():
            return str(path)
    raise SlideError("No font was found to draw the slides with")


@lru_cache(maxsize=64)
def _font(bold: bool, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(_font_file(bold), size)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: Any, width: int) -> list[str] | None:
    """Lines that fit the width, or None when one word alone is too wide."""
    lines = []
    for paragraph in text.split("\n"):
        line = ""
        for word in paragraph.split():
            if draw.textlength(word, font=font) > width:
                return None
            trial = f"{line} {word}".strip()
            if draw.textlength(trial, font=font) <= width:
                line = trial
            else:
                lines.append(line)
                line = word
        lines.append(line)
    return lines


class _Pen:
    def __init__(self, theme: str, number: int):
        self.ground, self.ink, self.accent, self.muted = THEMES[theme]
        self.image = Image.new("RGB", SIZE, self.ground)
        self.draw = ImageDraw.Draw(self.image)
        self.number = number
        self.y = MARGIN + 60

    def write(
        self, text: str, bottom: int, largest: int, smallest: int, *, bold=False,
        fill: str | None = None, left: int = MARGIN,
    ) -> None:  # fmt: skip
        """Text at the largest size that fits above ``bottom``, or a refusal."""
        for size in range(largest, smallest - 1, -4):
            font = _font(bold, size)
            lines = _wrap(self.draw, text, font, SIZE[0] - MARGIN - left)
            step = int(size * 1.3)
            if lines is not None and self.y + len(lines) * step <= bottom:
                for line in lines:
                    self.draw.text((left, self.y), line, font=font, fill=fill or self.ink)
                    self.y += step
                return
        raise SlideError(f"Slide {self.number} has too much text to read. Shorten it.")


def _is_figure(heading: str) -> bool:
    return bool(re.search(r"\d", heading)) and len(heading) <= 9


def render(
    slides: Sequence[dict[str, Any]], *, theme: str, brand: str, link: str = "", stamp: str = ""
) -> list[bytes]:
    """Each slide as a PNG. The last one carries the link, and a code to scan."""
    total = len(slides)
    pages = []
    for index, slide in enumerate(slides):
        pen = _Pen(theme, index + 1)
        pen.draw.rectangle([MARGIN, MARGIN, MARGIN + 120, MARGIN + 10], fill=pen.accent)
        first, last = index == 0, index == total - 1
        bottom = _FOOT
        if last and link:
            bottom = _code(pen, link)
        heading, text = slide["heading"], slide["text"]
        if first or last:
            pen.y = MARGIN + (180 if first else 70)
            pen.write(heading, pen.y + (560 if first else 300), 92, 48, bold=True)
        elif _is_figure(heading):
            pen.y = MARGIN + 240
            pen.write(heading, pen.y + 330, 230, 90, bold=True, fill=pen.accent)
        elif heading and not text and not slide["items"]:
            pen.y = MARGIN + 340
            pen.write(heading, bottom, 104, 44, bold=True)
        elif heading:
            pen.write(heading, pen.y + 420, 84, 44, bold=True)
        pen.y += 36
        if text:
            quote = text.startswith(">")
            pen.write(text.lstrip("> "), bottom, 56, 32, fill=pen.accent if quote else None)
            pen.y += 24
        for item in slide["items"]:
            top = pen.y
            pen.write(item, bottom, 50, 32, left=MARGIN + 60)
            pen.draw.ellipse([MARGIN, top + 18, MARGIN + 24, top + 42], fill=pen.accent)
            pen.y += 18
        small = _font(False, 28)
        foot = SIZE[1] - MARGIN
        pen.draw.text((MARGIN, foot), brand, font=small, fill=pen.accent)
        count = f"{index + 1}/{total}"
        width = pen.draw.textlength(count, font=small)
        pen.draw.text((SIZE[0] - MARGIN - width, foot), count, font=small, fill=pen.muted)
        if stamp:
            pen.draw.text((MARGIN, 40), stamp, font=small, fill=pen.muted)
        saved = io.BytesIO()
        pen.image.save(saved, "PNG", optimize=True)
        pages.append(saved.getvalue())
    return pages


def _code(pen: _Pen, link: str) -> int:
    """The QR code, with its quiet zone and the bare address under it."""
    import segno

    side = 330
    made = io.BytesIO()
    segno.make(link, error="m").save(made, kind="png", scale=20, border=4)
    code = Image.open(made).convert("RGB").resize((side, side), Image.Resampling.NEAREST)
    top = _FOOT - side - 70
    pen.image.paste(code, ((SIZE[0] - side) // 2, top))
    label = re.sub(r"^https?://(www\.)?|[?#].*$", "", link).rstrip("/")
    font = _font(True, 34)
    while pen.draw.textlength(label, font=font) > WIDTH:
        label = label[:-2].rstrip("…") + "…"
    width = pen.draw.textlength(label, font=font)
    pen.draw.text(((SIZE[0] - width) / 2, top + side + 14), label, font=font, fill=pen.accent)
    return top - 30
