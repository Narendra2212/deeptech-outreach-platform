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
        ReplyClass.WRONG_PERSON,
        r"not the right person|wrong person|no longer (work|with)|"
        r"left the (company|organi[sz]ation)|please contact|reach out to my colleague",
    ),
    (
        ReplyClass.NEGATIVE,
        r"not interested|no interest|no thank|we('ll| will) pass|not relevant|not a fit",
    ),
    (
        ReplyClass.NOT_NOW,
        r"not (right )?now|next (quarter|year|financial year)|later this year|"
        r"get back to (you|us) (in|after)|no budget (this|at)",
    ),
    (
        ReplyClass.POSITIVE,
        r"\binterested\b|sounds good|let'?s (talk|meet|schedule|discuss)|happy to (talk|meet)|"
        r"send (me |us )?(a |the |your )?(quote|quotation|proposal|brochure|details)|"
        r"schedule a (call|meeting|demo)|share (a |the |your )?(quote|quotation|proposal|details)",
    ),
    (ReplyClass.QUESTION, r"\?"),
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
