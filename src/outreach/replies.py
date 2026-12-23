"""Reading replies by fixed rules, and the opt-out link."""

from __future__ import annotations

import hashlib
import hmac
import re

from src.config.settings import Settings
from src.outreach.sending import normalize_address
from src.sales.enums import ReplyClass

# -- replies -----------------------------------------------------------------

_REPLY_RULES: list[tuple[ReplyClass, str]] = [
    (
        ReplyClass.BOUNCE,
        r"delivery status notification|undeliverable|address not found|"
        r"mailer-daemon|user unknown|recipient address rejected|550[ -]5\.1\.1",
    ),
    (
        ReplyClass.UNSUBSCRIBE,
        r"unsubscribe|opt[- ]?out|remove me|take me off|"
        r"stop (emailing|contacting|writing|messag)|do not (contact|email|write)|"
        r"don'?t (contact|email|write)|^\s*stop\W*$",
    ),
    (
        ReplyClass.OUT_OF_OFFICE,
        r"out of (the )?office|automatic reply|auto[- ]?reply|on (annual )?leave|"
        r"away from (my|the) (desk|office)",
    ),
    (
        ReplyClass.REFERRED,
        r"please (contact|write to|reach out to|speak (to|with))|reach out to my colleague|"
        r"(copying|cc'?ing|adding|looping in) (my |our )?(colleague|partner)|"
        r"(forwarded|passed) (this|your (note|email|mail|message)) (on )?to",
    ),
    (
        ReplyClass.WRONG_PERSON,
        r"not the right person|wrong person|no longer (work|with)|"
        r"left the (company|organi[sz]ation|firm|fund)",
    ),
    (
        ReplyClass.NEGATIVE,
        r"not interested|no interest|no thank|we('ll| will) pass|not relevant|not a fit|"
        r"outside (of )?our (mandate|thesis|focus)",
    ),
    (
        ReplyClass.NOT_NOW,
        r"not (right )?now|next (quarter|year|financial year)|later this year|"
        r"get back to (you|us) (in|after)|no budget (this|at)|"
        r"not (currently |actively |presently )?(investing|deploying)|"
        r"fully (deployed|invested|committed)|too early for us|"
        r"not making (any )?new investments",
    ),
    (
        ReplyClass.DECK_REQUESTED,
        r"(send|share|see|forward|have)\b.{0,40}\b(deck|presentation|one[- ]pager|teaser|"
        r"brochure)",
    ),
    (
        ReplyClass.MEETING_REQUESTED,
        r"let'?s (talk|meet|schedule|speak)|happy to (talk|meet|speak)|"
        r"(can|could|shall) we (talk|meet|speak|have a call)|"
        r"(schedule|set up|book|arrange) (a|an) \w* ?(call|meeting|demo|time)|"
        r"are you (free|available)|when (can|could) (we|you) (talk|meet|speak)",
    ),
    (
        ReplyClass.POSITIVE,
        r"\binterested\b|sounds good|let'?s discuss|"
        r"send (me |us )?(a |the |your )?(quote|quotation|proposal)|"
        r"share (a |the |your )?(quote|quotation|proposal)",
    ),
    (ReplyClass.QUESTION, r"\?|more (information|details|about)|(send|share)\b.{0,20}\bdetails"),
]
_QUOTED_RE = re.compile(r"^(>.*|On .{5,200} wrote:.*|-{2,} ?Original Message.*)$", re.M | re.I)


def classify_reply(text: str) -> ReplyClass:
    """Classify a reply by fixed rules, ignoring the quoted original.

    Order matters: a bounce quotes our message, and an opt-out always beats an
    otherwise friendly tone. Unclear is an answer, and a person reads it.
    """
    match = _QUOTED_RE.search(text)
    own = text[: match.start()] if match and match.start() > 0 else text
    for kind, pattern in _REPLY_RULES:
        if re.search(pattern, own, re.IGNORECASE | re.MULTILINE):
            return kind
    return ReplyClass.UNCLEAR


#: What a person could answer. Square brackets mark what only they can fill in,
#: and nothing with one left in it can be approved.
SUGGESTED: dict[ReplyClass, str] = {
    ReplyClass.POSITIVE: "Thank you for your reply. [Say what you propose as the next step, and "
    "when.]",
    ReplyClass.MEETING_REQUESTED: "Thank you. I would be glad to talk. [Offer two or three times, "
    "with the time zone.]\n\nIf none of these suit you, please suggest one that does.",
    ReplyClass.DECK_REQUESTED: "Thank you for asking. [Attach the cleared document, or paste the "
    "approved data-room link.]\n\nI would be glad to answer any questions once you have read it.",
    ReplyClass.QUESTION: "Thank you for your question. [Answer it. State only what can be shown, "
    "and say so where something is still planned.]",
    ReplyClass.NOT_NOW: "Thank you for letting me know. I will not follow up for now. If you are "
    "happy for me to write when there is real news, I will keep it short.",
    ReplyClass.NEGATIVE: "Thank you for letting me know. I will not follow up further.",
    ReplyClass.REFERRED: "Thank you for pointing me to the right person. I will write to them and "
    "mention your suggestion.",
    ReplyClass.WRONG_PERSON: "Thank you for letting me know, and apologies for the interruption. I "
    "will correct our records.",
}


# -- opting out ----------------------------------------------------------------


def _signature(address: str, settings: Settings) -> str:
    message = f"unsubscribe:{address}".encode()
    return hmac.new(settings.secret_key.encode(), message, hashlib.sha256).hexdigest()


def unsubscribe_token(address: str, settings: Settings) -> str:
    """A link token carrying the address and proof that we issued it."""
    address = normalize_address(address)
    return f"{address.encode().hex()}.{_signature(address, settings)}"


def address_from_token(token: str, settings: Settings) -> str | None:
    encoded, _, signature = token.partition(".")
    try:
        address = bytes.fromhex(encoded).decode()
    except ValueError:
        return None
    expected = _signature(address, settings)
    return address if hmac.compare_digest(signature.encode(), expected.encode()) else None


def unsubscribe_link(address: str, settings: Settings) -> str | None:
    # A default signing key would let anyone forge an opt-out for anyone.
    if not settings.public_base_url or settings.secret_key == "change-me":
        return None
    token = unsubscribe_token(address, settings)
    return f"{settings.public_base_url.rstrip('/')}/api/public/unsubscribe?token={token}"


def footer(address: str, settings: Settings) -> str:
    lines = ["If you would rather not hear from me, reply STOP and I will not write again."]
    if link := unsubscribe_link(address, settings):
        lines.append(f"Or opt out here: {link}")
    return "\n".join(lines)
