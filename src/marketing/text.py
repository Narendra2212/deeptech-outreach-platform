"""The platform's own first draft, and reading a carousel's slides out of its text.

Every format is kept as plain text a person can edit in one box. The drafts use
only what the brief and the records say; where something is missing they leave a
part in square brackets, which must be filled in before approval.
"""

from __future__ import annotations

import re
from typing import Any

from src.marketing.channels import CHANNELS, tracked
from src.marketing.models import ContentRun, Format

MAX_SLIDES = 10
_CAPTION = re.compile(r"^caption:\s*$", re.I | re.M)
_MISSING = "[Say in two or three sentences what the reader should take away]"


def read_carousel(text: str) -> tuple[list[dict[str, Any]], str]:
    """The slides and the caption. Each slide starts with a line like ``## Heading``."""
    slides_part, *rest = _CAPTION.split(text, maxsplit=1)
    slides = []
    for block in re.split(r"^##[ \t]*", slides_part, flags=re.M)[1:]:
        heading, _, body = block.partition("\n")
        lines = [line.strip() for line in body.strip().splitlines() if line.strip()]
        slides.append(
            {
                "heading": heading.strip(),
                "items": [line[2:].strip() for line in lines if line.startswith("- ")],
                "text": "\n".join(line for line in lines if not line.startswith("- ")),
            }
        )
    return slides, rest[0].strip() if rest else ""


def _tag(words: str) -> str:
    return "#" + "".join(
        w.upper() if len(w) < 3 else w[:1].upper() + w[1:]
        for w in re.findall(r"[A-Za-z0-9]+", words)
    )


def _fitted(parts: list[str], limit: int, keep: int) -> str:
    """As many parts as fit. The first ``keep`` and the last are left out last."""
    parts = [p for p in parts if p]
    while len("\n\n".join(parts)) > limit and len(parts) > keep + 1:
        parts.pop(-2)
    return "\n\n".join(parts)


def first_draft(run: ContentRun, fmt: Format, channel: str, company: dict[str, Any]) -> str:
    """``company`` has name, product, sectors and claims (verified ones only)."""
    spec = CHANNELS[channel]
    message = run.message or _MISSING
    points = [p["text"] for p in run.points]
    claims = company["claims"]
    about = f"{company['name']} works on {company['product']}." if company["product"] else ""
    ask = run.call_to_action or "Tell us how you deal with this today."
    link = tracked(run.link, channel, run.id) if run.link else ""
    action = f"{ask}\n{link}".strip()
    tags = " ".join(_tag(s) for s in company["sectors"][: spec.tags])
    listed = "\n".join(f"- {t}" for t in points + claims)

    if fmt == Format.ARTICLE:
        sources = [p["source_url"] for p in run.points if p.get("source_url")]
        why = "\n\n".join(points) or "[Explain the problem, with an example from your own work]"
        return "\n\n".join(
            part for part in (
                f"# {run.topic}", message, "## Why it matters", why,
                "## How we approach it", " ".join([about, *claims]).strip()
                or "[Say what we do about it, and what we do not do yet]",
                "## What comes next", action,
                "## Sources\n\n" + "\n".join(f"- {s}" for s in dict.fromkeys(sources))
                if sources else "",
            ) if part
        )  # fmt: skip

    if fmt == Format.CAROUSEL:
        slides = [(run.topic, message)]
        slides += [(p.split(".")[0][:60], p) if len(p) > 60 else (p, "") for p in points[:6]]
        if claims:
            slides.append(("What our product does", "\n".join(f"- {c}" for c in claims[:4])))
        slides.append((ask, about))
        blocks = [f"## {heading}\n{text}".strip() for heading, text in slides[:MAX_SLIDES]]
        caption = _fitted([message, about, action, tags], spec.limit, 1)
        return "\n\n".join([*blocks, f"Caption:\n{caption}"])

    if fmt == Format.VIDEO_SCRIPT:
        scenes = [(run.topic, message), *((p.split(".")[0][:60], p) for p in points[:5])]
        scenes += [("Our product", " ".join(claims))] if claims else []
        scenes.append((link or company["name"], f"{about} {ask}".strip()))
        return "\n\n".join(
            [f"Title: {run.topic}"]
            + [
                f"Scene {n}\nOn screen: {shown}\nSay: {said}"
                for n, (shown, said) in enumerate(scenes, 1)
            ]
        )

    opening = f"{run.topic}\n\n{message}" if len(message) + len(run.topic) < 1200 else message
    if spec.limit <= 500:
        opening = message if run.message else f"{run.topic}\n\n{_MISSING}"
    return _fitted([opening, listed, about, tags, action], spec.limit, 1)
