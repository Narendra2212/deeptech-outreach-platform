"""Deterministic compliance gate for every outbound message and public post.

The rules are Aerora's: promises nobody can keep, claims about ourselves that need proof, and
statements that a company at the prototype stage must not make. They follow
`src/marketing/checks.py`, which holds the same rules for the platform's own content screen.
This is a safety net, not legal advice: have a lawyer review the rule set once.
"""

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

_FACTS = json.loads((Path(__file__).parent / "data" / "product_facts.json").read_text("utf-8"))

#: Said wherever our own product is promoted. Change it in product_facts.json when the company
#: is past the prototype stage; every post, slide, end card and article reads it from here.
NOTICE_FULL: str = _FACTS["notice_full"]
NOTICE_SHORT: str = _FACTS["notice_short"]
#: What `check` calls the notice it added itself, so no screen shows it as a problem.
NOTICE_RULE = "prototype_notice_added"

# Public, promotional content must carry the notice.
PUBLIC_CHANNELS = {
    "x",
    "telegram",
    "linkedin",
    "blog",
    "ad",
    "youtube",
    "instagram",
    "threads",
    "facebook",
    "youtube_short",
    "reels",
    "reddit",
    "quora",
    "discord",
    "whatsapp",
    "devto",
    "medium",
    "hashnode",
    "peerlist",
    "indiehackers",
}

BLOCK_PATTERNS = {
    "unkeepable_promise": r"\b(guarantee[ds]?|risk[- ]?free|zero[- ](?:risk|accidents?|defects?)|never fails?|"
    r"100\s*%\s*(?:safe|accurate|reliable|coverage)|completely safe|accident[- ]free|"
    r"assured (?:returns?|results?|savings?)|double your)\b",
    "job_replacement": r"\b(replaces?|replacing|eliminates?|gets? rid of)\s+(?:all\s+|the\s+|human\s+|your\s+)*"
    r"(?:painters?|workers?|labou?rers?|jobs)\b",
    "fundraising_offer": r"\b(invest in (?:us|aerora)|equity stake|open to investors|looking for investors|"
    r"(?:seed|angel|funding) round is open)\b",
}
#: True only if a verified company fact says so, so blocked when the sentence is about us. The
#: same words about somebody else ("a DGCA type certified drone") are ordinary reporting.
CLAIM_PATTERNS = {
    "claim_needs_proof": r"\b(certified|patent(?:ed|s)?|award[- ]winning|world'?s first|india'?s first|"
    r"market leader|field[- ]proven|dgca[- ]approved|type[- ]approved|trusted by|"
    r"already deployed|in partnership with|our (?:customers|clients)|customers include)\b",
    "performance_figure": r"\b\d+(?:\.\d+)?\s*(?:%|x|times)\s*(?:faster|cheaper|safer|less|more|lower|fewer|"
    r"savings?|better|quicker|reduction)\b",
}
WARN_PATTERNS = {
    "superlative": r"\b(best|leading|fastest|cheapest|safest|number one|no\. ?1)\b",
    "urgency_pressure": r"\b(last chance|only today|act now|don'?t miss out)\b",
    "raising_money": r"\b(raising (?:a|our)|(?:seed|angel|funding) round)\b",
}

_ABOUT_US = re.compile(r"\b(we|we're|we've|our|ours|us|aerora(?:'s)?)\b", re.I)
#: "We are not certified yet" claims nothing.
_DENIED = re.compile(r"\b(not|no|never|without|before|until|isn'?t|aren'?t)\b[^.!?\n]*$", re.I)
_SENTENCE = re.compile(r"[^.!?\n]*(?:\.(?=\d)[^.!?\n]*)*[.!?\n]?")


@dataclass
class ComplianceResult:
    ok: bool
    blocking: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    fixed_text: str | None = None

    def as_dict(self):
        return asdict(self)


def _find(patterns, text):
    hits = []
    for name, pat in patterns.items():
        for m in re.finditer(pat, text, flags=re.IGNORECASE):
            hits.append({"rule": name, "match": m.group(0)})
    return hits


def own_claims(text: str, proof: str | None = None) -> list[dict]:
    """Claims about ourselves with no verified company fact behind them."""
    hits = []
    for sentence in _SENTENCE.findall(text or ""):
        if not _ABOUT_US.search(sentence):
            continue
        for name, pat in CLAIM_PATTERNS.items():
            for m in re.finditer(pat, sentence, flags=re.IGNORECASE):
                if _DENIED.search(sentence[: m.start()]):
                    continue
                if proof is None:
                    from . import company

                    proof = company.proof()
                if m.group(0).lower() not in proof:
                    hits.append({"rule": name, "match": m.group(0)})
    return hits


def promotes_us(text: str) -> bool:
    """Whether the text names the company or its site. A post that only teaches needs no notice."""
    site = re.sub(r"^https?://(www\.)?", "", _FACTS["url"])
    low = (text or "").lower()
    return "aerora" in low or site in low


def has_notice(text: str) -> bool:
    low = " ".join((text or "").split()).lower()
    return NOTICE_FULL.split(".")[0].lower() in low or NOTICE_SHORT.lower() in low


def check(text: str, channel: str, kind: str = "content") -> ComplianceResult:
    blocking = _find(BLOCK_PATTERNS, text) + own_claims(text)
    warnings = _find(WARN_PATTERNS, text)
    fixed = None

    if channel in PUBLIC_CHANNELS and kind in ("content", "ad"):
        if promotes_us(text) and not has_notice(text):
            # Auto-append rather than block: the fix is mechanical.
            notice = NOTICE_SHORT if channel == "x" else NOTICE_FULL
            fixed = f"{text.rstrip()}\n\n{notice}"
            warnings.append({"rule": NOTICE_RULE, "match": notice})

    if channel == "email" and "{{unsubscribe_url}}" not in text:
        fixed = f"{(fixed or text).rstrip()}\n\n—\nDon't want these emails? Unsubscribe: {{{{unsubscribe_url}}}}"
        warnings.append({"rule": "unsubscribe_added", "match": "unsubscribe footer"})

    return ComplianceResult(ok=not blocking, blocking=blocking, warnings=warnings, fixed_text=fixed)
