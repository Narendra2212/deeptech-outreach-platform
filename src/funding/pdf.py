"""An application or a round's summary as a PDF to read, share or keep."""

from __future__ import annotations

from io import BytesIO
from typing import Any
from xml.sax.saxutils import escape


def _plain(text: Any) -> str:
    # The built-in fonts know neither the rupee sign nor some dashes.
    text = str(text).replace("₹", "INR ").replace("\u2011", "-")
    return text.encode("cp1252", "replace").decode("cp1252")


def render(
    title: str,
    lead: list[tuple[str, Any]],
    sections: list[dict[str, Any]],
    *,
    draft: str | None = None,
    tables: list[tuple[str, list[list[Any]]]] = (),  # type: ignore[assignment]
) -> bytes:
    """``draft`` is printed across every page while the text is not final."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    styles = getSampleStyleSheet()

    def para(text: Any, style: str = "BodyText"):
        # Escaped: reportlab reads its own markup in paragraph text.
        return Paragraph(escape(_plain(text)).replace("\n", "<br/>"), styles[style])

    story = [para(title, "Title")]
    story += [para(f"{name}: {value}") for name, value in lead if value]
    story.append(Spacer(1, 4 * mm))
    for number, section in enumerate(sections, start=1):
        story.append(para(f"{number}. {section['title']}", "Heading2"))
        story += [para(p) for p in (section.get("text") or "").split("\n\n") if p.strip()]
    for heading, rows in tables:
        if len(rows) < 2:
            continue
        made = Table(
            [[para(c) for c in row] for row in rows],
            colWidths=[(170 / len(rows[0])) * mm] * len(rows[0]),
            repeatRows=1,
        )
        made.setStyle(
            TableStyle(
                [
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ]
            )
        )
        story += [para(heading, "Heading2"), made]

    def mark(canvas, page):
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.grey)
        canvas.drawRightString(190 * mm, 10 * mm, f"Page {page.page}")
        if draft:
            canvas.setFont("Helvetica-Bold", 40)
            canvas.setFillColor(colors.Color(0.8, 0.1, 0.1, alpha=0.15))
            canvas.translate(105 * mm, 148 * mm)
            canvas.rotate(45)
            canvas.drawCentredString(0, 0, _plain(draft))
        canvas.restoreState()

    out = BytesIO()
    SimpleDocTemplate(
        out, pagesize=A4, title=_plain(title), topMargin=18 * mm, bottomMargin=18 * mm,
        leftMargin=20 * mm, rightMargin=20 * mm,
    ).build(story, onFirstPage=mark, onLaterPages=mark)  # fmt: skip
    return out.getvalue()
