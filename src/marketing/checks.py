"""Rules every text is held to before a person may approve it.

The gate follows the one in VyomQuant Growth OS: some findings stop the text,
others are shown to the approver. The rules here are Aerora's. They are a net,
not legal advice.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from src.marketing.channels import CHANNELS
from src.marketing.models import Format
from src.marketing.text import MAX_SLIDES, read_carousel

#: Nobody can keep these promises.
_PROMISES = re.compile(
    r"\b(guarantee[ds]?|risk[- ]?free|zero[- ](risk|accidents?|defects?)|100\s?% (safe|accurate|"
    r"reliable)|never fails?|completely safe|assured (returns?|results?)|double your)\b",
    re.I,
)
#: True only if a verified claim or fact says so.
_NEEDS_PROOF = re.compile(
    r"\b(certified|certification|patent(ed|s)?|award[- ]winning|world'?s first|india'?s first|"
    r"market leader|proven|approved by|dgca[- ]approved|our customers|customers include|"
    r"trusted by|already deployed|in partnership with)\b",
    re.I,
)
#: "We are not certified yet" claims nothing.
_DENIED = re.compile(r"\b(not|no|never|without|before)\b[^.!?\n]*$", re.I)
_SUPERLATIVE = re.compile(r"\b(best|leading|fastest|cheapest|safest|number one|no\. ?1)\b", re.I)
_FUNDRAISING = re.compile(
    r"\b(invest in (us|aerora)|raising (a|our)|(seed|angel|funding) round|equity stake|"
    r"open to investors|looking for investors)\b",
    re.I,
)
_PRESSURE = re.compile(r"\b(last chance|only today|act now|don'?t miss out)\b", re.I)
_BLANK = re.compile(r"\[[^\]\n]{3,}\](?!\()")
_FIGURE = re.compile(r"(?<![A-Za-z\d])\d[\d,]*(?:\.\d+)?")
_LINK = re.compile(r"https?://[^\s)>\"]+")
_TAG = re.compile(r"(?<!\w)#[A-Za-z]\w*")
#: Numbers that only give order: "Scene 2", list markers and Markdown headings.
_ORDER = re.compile(r"^\s*(scene \d+|\d+[.)])", re.I | re.M)


@dataclass
class Findings:
    #: These stop it.
    problems: list[str] = field(default_factory=list)
    #: These the approver should look at.
    warnings: list[str] = field(default_factory=list)


def _hits(pattern: re.Pattern, text: str) -> list[str]:
    return list(dict.fromkeys(m.group(0) for m in pattern.finditer(text)))


def _figures(text: str) -> set[str]:
    return {f.replace(",", "").rstrip(".") for f in _FIGURE.findall(text)}


def check(
    text: str, *, fmt: Format, channel: str, facts: list[dict[str, Any]], links: list[str]
) -> Findings:
    """``facts`` are {"text", "checked", "kind"}; ``links`` are the addresses it may carry.

    A point from the brief with a source supports a figure. Only what the company
    has verified about itself supports a certificate, a patent or a customer.
    """
    found = Findings()
    if not text.strip():
        found.problems.append("There is no text")
        return found
    checked = [f for f in facts if f["checked"]]
    proof = " ".join(f["text"] for f in checked if f["kind"] == "company").lower()
    sourced = " ".join(f["text"] for f in checked)

    for words in _hits(_BLANK, text):
        found.problems.append(f"Fill in {words}")
    for words in _hits(_PROMISES, text):
        found.problems.append(f"“{words}” is a promise nobody can keep")
    for words in dict.fromkeys(
        m.group(0)
        for m in _NEEDS_PROOF.finditer(text)
        if not _DENIED.search(text[max(0, m.start() - 30) : m.start()])
    ):
        if words.lower() not in proof:
            found.problems.append(f"“{words}” needs a verified fact or product claim that says so")
    limit = CHANNELS[channel].limit
    size = len(text)
    if fmt == Format.CAROUSEL:
        slides, caption = read_carousel(text)
        size = len(caption)
        if not 2 <= len(slides) <= MAX_SLIDES:
            found.problems.append(
                f"A carousel has 2 to {MAX_SLIDES} slides; this has {len(slides)}"
            )
        if not caption:
            found.problems.append("The caption is missing")
    if size > limit:
        what = "The caption" if fmt == Format.CAROUSEL else "It"
        found.problems.append(
            f"{what} is {size} characters; {CHANNELS[channel].label} takes {limit}"
        )

    plain = _ORDER.sub("", _LINK.sub("", text))
    if extra := sorted(_figures(plain) - _figures(sourced)):
        found.warnings.append(f"No checked source for these figures: {', '.join(extra[:8])}")
    known = {link.rstrip("/") for link in links}
    for link in dict.fromkeys(link.rstrip(".,/") for link in _LINK.findall(text)):
        if link not in known:
            found.warnings.append(f"Check this link: {link}")
    for words in _hits(_SUPERLATIVE, text):
        found.warnings.append(f"“{words}” compares us with others; be ready to prove it")
    for words in _hits(_FUNDRAISING, text):
        found.warnings.append(
            f"“{words}”: ask your lawyer before speaking in public about raising money"
        )
    for words in _hits(_PRESSURE, text):
        found.warnings.append(f"“{words}” puts pressure on the reader")
    tags = _hits(_TAG, text)
    if len(tags) > CHANNELS[channel].tags and fmt in (Format.POST, Format.CAROUSEL):
        found.warnings.append(
            f"{len(tags)} hashtags; {CHANNELS[channel].tags} or fewer suit "
            f"{CHANNELS[channel].label}"
        )
    return found
