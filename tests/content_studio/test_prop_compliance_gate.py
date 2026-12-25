"""Property 5: no outbound send bypasses the compliance gate.

Feature: unified-platform-integration
Property 5: No outbound send bypasses the compliance gate
Validates: Requirements 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.8

save_draft in common.py is the only writer of the drafts table, so it is the gate that every
outbound message passes through. The assertions read the persisted row rather than the return
value: what stops a send is the stored status, not what the function reported on the way past.

The gate rewrites the body before storing it, appending the prototype notice or an unsubscribe
footer. The interesting re-check is therefore against the stored body, not the submitted one:
an auto-fix that introduced a blocking phrase would leave a sendable row whose own text fails
the gate. test_no_sendable_row_holds_a_blocking_body is that metamorphic check.

Needs a database. The verdict is pure, but the subject under test is persistence.
"""

import os

import pytest
from hypothesis import given, settings, strategies as st

os.environ.setdefault("CONTENT_STUDIO_API_KEY", "k")
os.environ.setdefault("ADMIN_PASSWORD", "p")
os.environ.setdefault("ADMIN_USER", "admin")
os.environ.setdefault("PRODUCT_WEBHOOK_SECRET", "s")
os.environ.setdefault("SMTP_FROM", "n@aeroradynamics.in")

from src.content_studio import compliance  # noqa: E402
from src.content_studio.common import save_draft  # noqa: E402
from src.content_studio.db import one  # noqa: E402

#: Statuses from which an outbound send is permitted, or which mean one already happened.
SENDABLE = ("approved", "auto_approved", "sent")

#: The kinds the drafts table CHECK constraint admits. "ad" is a compliance channel kind, not
#: a persistable draft kind, so it cannot appear here.
KINDS = ("outreach", "followup", "activation", "content", "reply")

#: One phrase per BLOCK_PATTERNS rule, so every blocking rule is reachable from the generator.
BLOCKING = {
    "unkeepable_promise": "a guaranteed finish on every wall",
    "job_replacement": "this machine replaces painters",
    "fundraising_offer": "come and invest in us today",
}

#: Claims about ourselves, which block only because no verified fact backs them.
OWN_CLAIMS = {
    "claim_needs_proof": "Our drone is DGCA-approved.",
    "performance_figure": "Aerora paints 40% faster.",
}

#: Phrases that must never block: one per WARN_PATTERNS rule plus plain prose. A warning is
#: not a block, and conflating the two is the most likely way this gate could go wrong.
SAFE = {
    "superlative": "the best time to paint is a dry morning",
    "urgency_pressure": "last chance to join the site visit",
    "raising_money": "a drone maker closed its seed round",
    "somebody_elses": "A DGCA-approved drone from another maker flew 20% less.",
    "denied": "Our prototype is not certified yet.",
    "plain_one": "Surface preparation is the main reason coatings last.",
}

#: Free text PostgreSQL will store verbatim. NUL is excluded because a TEXT column rejects it,
#: which would surface a generator defect as a property failure.
FILLER = st.text(alphabet="abcdefg HIJ.,!0123", max_size=24)

CHANNELS = st.sampled_from(sorted(compliance.PUBLIC_CHANNELS | {"email", "none"}))
PUBLIC = st.sampled_from(sorted(compliance.PUBLIC_CHANNELS))
KIND = st.sampled_from(KINDS)

SAFE_PHRASES = st.lists(st.sampled_from(sorted(SAFE.values())), min_size=1, max_size=3)
BLOCK_PHRASES = st.lists(st.sampled_from(sorted(BLOCKING.values())), min_size=1, max_size=2)


def _body(parts, filler):
    return " ".join(list(parts) + [filler]).strip()


MIXED_BODY = st.builds(
    lambda safe, blocking, filler: _body(safe + blocking, filler),
    SAFE_PHRASES,
    st.lists(st.sampled_from(sorted(BLOCKING.values())), max_size=2),
    FILLER,
)
BLOCKING_BODY = st.builds(lambda parts, filler: _body(parts, filler), BLOCK_PHRASES, FILLER)
SAFE_BODY = st.builds(lambda parts: _body(parts, ""), SAFE_PHRASES)


@pytest.fixture(scope="module", autouse=True)
def migrated():
    """Module-scoped so Hypothesis never re-enters a function-scoped fixture per example."""
    from src.content_studio import migrate

    migrate.run()


def _persist(kind, channel, body):
    """Save one draft and read back the row as it was actually stored."""
    row = save_draft(kind, channel, "subject", body)
    return one("SELECT status, body, compliance FROM drafts WHERE id = %s", (row["id"],))


# ---------- generator guards: a vacuous property is worse than no property ----------


def test_the_blocking_vocabulary_covers_every_rule():
    """A new BLOCK_PATTERNS rule with no phrase here would silently go untested."""
    assert set(BLOCKING) == set(compliance.BLOCK_PATTERNS), set(compliance.BLOCK_PATTERNS) ^ set(
        BLOCKING
    )
    for rule, phrase in sorted(BLOCKING.items()):
        hits = {hit["rule"] for hit in compliance.check(phrase, "x").blocking}
        assert rule in hits, (rule, phrase, hits)


def test_a_claim_about_us_blocks_until_a_verified_fact_backs_it(monkeypatch):
    from src.content_studio import company

    assert set(OWN_CLAIMS) == set(compliance.CLAIM_PATTERNS)
    monkeypatch.setattr(company, "proof", lambda: "")
    for rule, phrase in OWN_CLAIMS.items():
        assert rule in {h["rule"] for h in compliance.check(phrase, "x").blocking}, phrase
    monkeypatch.setattr(company, "proof", lambda: "type certificate: dgca-approved in 2027")
    assert compliance.check(OWN_CLAIMS["claim_needs_proof"], "x").ok
    assert not compliance.check(OWN_CLAIMS["performance_figure"], "x").ok


def test_the_safe_vocabulary_really_is_safe():
    """If these began to block, the clean-body property would pass for the wrong reason."""
    for name, phrase in sorted(SAFE.items()):
        assert compliance.check(phrase, "x").ok, (name, phrase)


@settings(max_examples=120, deadline=None)
@given(kind=KIND, channel=CHANNELS, body=BLOCKING_BODY)
def test_a_blocking_body_is_persisted_as_rejected(kind, channel, body):
    """R7.1, R7.2, R7.3. A blocking finding reaches the database as a refusal."""
    stored = _persist(kind, channel, body)
    assert stored["status"] == "rejected", (kind, channel, stored["status"])
    assert stored["compliance"]["ok"] is False
    assert stored["compliance"]["blocking"]


@settings(max_examples=120, deadline=None)
@given(kind=KIND, channel=CHANNELS, body=SAFE_BODY)
def test_a_clean_body_is_never_persisted_as_rejected(kind, channel, body):
    """R7.4, R7.8. A warning annotates, it does not refuse."""
    stored = _persist(kind, channel, body)
    assert stored["status"] != "rejected", (kind, channel, stored["compliance"])
    assert stored["compliance"]["ok"] is True


@settings(max_examples=200, deadline=None)
@given(kind=KIND, channel=CHANNELS, body=MIXED_BODY)
def test_no_sendable_row_holds_a_blocking_body(kind, channel, body):
    """R7.3, R7.6. Metamorphic: re-check the body the gate itself chose to store. A sendable
    row whose own stored text fails the gate is the exact bypass this property excludes."""
    stored = _persist(kind, channel, body)
    recheck = compliance.check(stored["body"], channel, kind)
    if recheck.blocking:
        assert stored["status"] == "rejected", (kind, channel, recheck.blocking)
    assert not (stored["status"] in SENDABLE and recheck.blocking)


@settings(max_examples=120, deadline=None)
@given(channel=PUBLIC, body=MIXED_BODY)
def test_a_public_channel_content_draft_always_stores_the_disclaimer(channel, body):
    """R7.5. The prototype notice is appended by the gate to anything that names us, so it is on
    the stored body even when the draft is rejected: nothing can be lifted out and posted bare."""
    stored = _persist("content", channel, "Aerora Dynamics. " + body)
    text = stored["body"].lower()
    opening = compliance.NOTICE_FULL.split(".")[0].lower()
    assert opening in text or compliance.NOTICE_SHORT.lower() in text, (channel, stored["body"])


@settings(max_examples=80, deadline=None)
@given(body=MIXED_BODY)
def test_an_email_draft_always_stores_an_unsubscribe_placeholder(body):
    """R7.7. The one-click opt-out is not optional, and the gate is where it is inserted."""
    stored = _persist("outreach", "email", body)
    assert "{{unsubscribe_url}}" in stored["body"]


def test_a_post_that_only_teaches_needs_no_notice():
    result = compliance.check("Paint does not hold on damp steel.", "linkedin")
    assert result.ok and result.fixed_text is None
