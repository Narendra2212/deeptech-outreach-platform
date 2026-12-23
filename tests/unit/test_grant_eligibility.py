"""Eligibility rules, and reading conditions, feeds and PDFs. No network, no database."""

from datetime import date
from io import BytesIO

import pytest

from src.company.models import FactStatus
from src.company.profile import CompanyProfile, Known, ProfileError, clean
from src.grants.applications import GrantError
from src.grants.eligibility import Outcome, RuleError, assess_eligibility, clean_rule_value
from src.grants.programmes import Reader, feed_items, page_text, pdf_text
from src.grants.rules import Finding, Rule, RuleKind, rules_in
from src.utils.site import SiteError

TODAY = date(2026, 12, 23)
SUPPORT = [{"source": "State government", "amount": "500000", "currency": "INR",
            "purpose": "prototype"}]  # fmt: skip


def profile(status=FactStatus.VERIFIED, **changes):
    values = {
        "country": "India",
        "state": "Uttar Pradesh",
        "incorporated_on": "2024-07-10",
        "dpiit_recognised": True,
        "udyam_registered": True,
        "incubated": True,
        "sectors": ["drones", "robotics"],
        "stage": "prototype",
        "prior_support": SUPPORT,
    } | changes
    return CompanyProfile(
        {k: Known(v, status, "certificate") for k, v in values.items() if v is not None}
    )


def rule(kind, value=None, **more):
    return Rule(RuleKind(kind), value, **({"confirmed": True} | more))


INDIA = rule("country", ["india"])


def outcome(*rules, who=None, **more):
    return assess_eligibility(rules, who or profile(), today=TODAY, **more).outcome


@pytest.mark.parametrize(
    "rules, who, expected",
    [
        ([INDIA, rule("dpiit"), rule("max_age_years", "10")], None, Outcome.ELIGIBLE),
        ([INDIA, rule("dpiit")], profile(FactStatus.UNVERIFIED), Outcome.POTENTIALLY_ELIGIBLE),
        ([rule("country", ["united states"])], None, Outcome.INELIGIBLE),
        ([rule("country", ["UK", "Indian"])], None, Outcome.ELIGIBLE),
        ([INDIA, rule("max_age_years", "2")], None, Outcome.INELIGIBLE),
        ([INDIA, rule("min_trl", 6)], profile(trl=5), Outcome.INELIGIBLE),
        # Not recorded is not the same as not met.
        ([INDIA, rule("min_trl", 6)], None, Outcome.INSUFFICIENT_INFORMATION),
        ([INDIA, rule("max_revenue", "1000000")], None, Outcome.INSUFFICIENT_INFORMATION),
        ([], None, Outcome.INSUFFICIENT_INFORMATION),
        # Software read it, so a person has to look before it rules us out or in.
        ([rule("country", ["united states"], confirmed=False)], None, Outcome.MANUAL_VERIFICATION),
        ([INDIA, rule("dpiit", confirmed=False)], None, Outcome.MANUAL_VERIFICATION),
        ([INDIA, rule("partner")], None, Outcome.MANUAL_VERIFICATION),
        ([INDIA, rule("partner", ruling=Finding.MET, ruling_evidence="MoU")], None,
         Outcome.ELIGIBLE),
        ([INDIA, rule("partner", ruling=Finding.NOT_MET, ruling_evidence="none")], None,
         Outcome.INELIGIBLE),
        # An overseas funder's silence about India is not permission.
        ([rule("dpiit")], None, Outcome.MANUAL_VERIFICATION),
        ([INDIA, rule("sector", ["healthcare"])], None, Outcome.MANUAL_VERIFICATION),
        ([INDIA, rule("sector", ["drone technology"])], None, Outcome.ELIGIBLE),
        ([INDIA, rule("msme", is_mandatory=False)], profile(udyam_registered=False),
         Outcome.ELIGIBLE),
        ([INDIA, rule("stage", ["growth"])], None, Outcome.INELIGIBLE),
        ([INDIA, rule("state", ["bihar"])], None, Outcome.INELIGIBLE),
    ],
)  # fmt: skip
def test_the_five_outcomes(rules, who, expected):
    assert outcome(*rules, who=who) == expected


def test_a_plan_or_assumption_is_not_a_fact():
    who = profile(trl=7)
    who.facts["trl"] = Known(7, FactStatus.PLAN)
    assert outcome(INDIA, rule("min_trl", 6), who=who) == Outcome.INSUFFICIENT_INFORMATION


def test_earlier_support_is_disclosed_and_judged_by_the_rule():
    plain = assess_eligibility([INDIA], profile(), today=TODAY)
    assert plain.outcome == Outcome.ELIGIBLE  # Having had support rules nothing out by itself.
    assert "500,000 from State government" in plain.disclosures[0]
    assert outcome(INDIA, rule("max_prior_support", "1000000")) == Outcome.ELIGIBLE
    assert outcome(INDIA, rule("max_prior_support", "400000")) == Outcome.INELIGIBLE
    same = rule("not_already_supported", ["the state government"])
    assert outcome(INDIA, same) == Outcome.INELIGIBLE
    other = rule("not_already_supported", ["central ministry"])
    assert outcome(INDIA, other) == Outcome.MANUAL_VERIFICATION
    unknown = profile(prior_support=None)
    assert outcome(INDIA, other, who=unknown) == Outcome.INSUFFICIENT_INFORMATION
    assert outcome(INDIA, other, who=profile(prior_support=[])) == Outcome.ELIGIBLE


def test_a_closed_programme_and_an_age_on_the_day():
    assert outcome(INDIA, closes_on=date(2026, 12, 22)) == Outcome.INELIGIBLE
    assert outcome(INDIA, closes_on=date(2026, 12, 22), is_rolling=True) == Outcome.ELIGIBLE
    limit = [INDIA, rule("max_age_years", "2")]
    on_the_day = assess_eligibility(limit, profile(), today=date(2026, 7, 10))
    the_next = assess_eligibility(limit, profile(), today=date(2026, 7, 11))
    assert (on_the_day.outcome, the_next.outcome) == (Outcome.ELIGIBLE, Outcome.INELIGIBLE)


def test_every_answer_carries_its_evidence():
    shown = assess_eligibility(
        [rule("dpiit", quote="Must be DPIIT recognised", source_url="https://f.example")], profile()
    ).as_dict()
    check = shown["checks"][0]
    assert check["quote"] and check["source_url"] and check["fact_evidence"] == "certificate"


def test_conditions_are_read_off_a_page_as_proposals():
    text = (
        "Who can apply. Indian startups recognised by DPIIT. The company must not be more than "
        "10 years old from the date of incorporation. Applicants need TRL 4 to TRL 7.\n"
        "A consortium with an academic partner is required."
    )
    found = {r.kind: r for r in rules_in(text, trl_min=4, trl_max=7)}
    assert found[RuleKind.COUNTRY].value == ["india"]
    assert found[RuleKind.MAX_AGE_YEARS].value == "10"
    assert found[RuleKind.MIN_TRL].value == 4 and found[RuleKind.PARTNER].quote
    assert RuleKind.DPIIT in found and not any(r.confirmed for r in found.values())
    assert rules_in("A page about the weather in India over ten years.") == []


@pytest.mark.parametrize(
    "key, value",
    [("trl", 12), ("trl", "high"), ("incorporated_on", "10/07/2024"), ("stage", "unicorn"),
     ("patents", "3"), ("prior_support", [{"amount": "5"}]), ("annual_revenue", "-1"),
     ("indian_ownership_percent", "120"), ("dpiit_recognised", "maybe"), ("sectors", " , ")],
)  # fmt: skip
def test_the_profile_refuses_what_makes_no_sense(key, value):
    with pytest.raises(ProfileError):
        clean(key, value)


def test_rule_values_are_checked():
    assert clean_rule_value(RuleKind.COUNTRY, "India, UK") == ["india", "uk"]
    for kind, value in (("stage", "unicorn"), ("max_trl", 11), ("max_revenue", "lots")):
        with pytest.raises(RuleError):
            clean_rule_value(RuleKind(kind), value)


RSS = """<rss><channel><item><title>Drone challenge</title><link>https://f.example/a</link>
<description>&lt;p&gt;Indian startups. Up to Rs. 20 lakh.&lt;/p&gt;</description></item></channel></rss>"""
ATOM = """<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Call two</title>
<link rel="self" href="https://f.example/x"/><link href="https://f.example/b"/>
<summary>Grants</summary></entry></feed>"""


def test_feeds_are_read_and_hostile_ones_refused():
    assert feed_items(RSS) == [
        ("Drone challenge", "https://f.example/a", "Indian startups. Up to Rs. 20 lakh.")
    ]
    assert feed_items(ATOM) == [("Call two", "https://f.example/b", "Grants")]
    bomb = '<!DOCTYPE x [<!ENTITY a "aaaa">]><rss><item><title>&a;</title></item></rss>'
    for bad in (bomb, "<html><p>not a feed"):
        with pytest.raises(SiteError):
            feed_items(bad)


async def test_a_feed_source_opens_only_what_robots_allows():
    from types import SimpleNamespace

    from src.grants.discovery import CrawlBudget
    from src.grants.models import GrantSource, SourceKind

    pages = {
        "https://f.example/feed": RSS,
        "https://f.example/robots.txt": "User-agent: *\nDisallow: /a",
    }
    opened = []

    class Fetcher:
        async def fetch(self, url):
            opened.append(url)
            return pages[url], pages[url]

    settings = SimpleNamespace(
        crawl_delay=0, company_sectors=["drone"], user_agent="x", robotstxt_obey=True
    )
    reader = Reader(settings, Fetcher(), CrawlBudget(min_interval_seconds=0))
    source = GrantSource(
        name="f", url="https://f.example/feed", kind=SourceKind.FEED, country="india"
    )
    read = await reader.read(source)
    assert "https://f.example/a" not in opened
    assert read.grants[0].funding_max == 2_000_000 and read.grants[0].conditions


def test_pdf_text():
    from reportlab.pdfgen.canvas import Canvas

    out = BytesIO()
    canvas = Canvas(out)
    canvas.drawString(50, 700, "The applicant must be DPIIT recognised.")
    canvas.save()
    assert "DPIIT recognised" in pdf_text(out.getvalue())
    blank = BytesIO()
    canvas = Canvas(blank)
    canvas.showPage()
    canvas.save()
    for bad in (blank.getvalue(), b"%PDF-1.4 rubbish"):
        with pytest.raises(GrantError):
            pdf_text(bad)


def test_page_text_leaves_out_scripts():
    assert page_text("<script>grant()</script><p>One</p><p>Two</p>") == "One\nTwo"
