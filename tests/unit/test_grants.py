"""Tests for grant extraction, eligibility matching and discovery.

Extraction gets the most attention because a wrongly parsed deadline is worse
than a missing one: a missing deadline prompts someone to check, a wrong one
does not.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from src.grants import (
    CompanyEligibility,
    CrawlBudget,
    GrantDiscoveryService,
    RobotsCache,
    Urgency,
    assess_grant,
    deadline_urgency,
    extract_deadline,
    extract_funding_range,
    extract_trl_range,
    is_rolling_deadline,
    looks_like_grant_link,
    parse_grant_page,
    rank_grants,
)
from src.grants.extraction import ExtractedGrant

D = Decimal


# --------------------------------------------------------------------------
# Deadline extraction
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Application deadline: 15 March 2027", date(2027, 3, 15)),
        ("Deadline: March 15, 2027", date(2027, 3, 15)),
        ("Closing date: 2027-03-15", date(2027, 3, 15)),
        ("Last date: 15/03/2027", date(2027, 3, 15)),
        ("Applications close 15 Mar 2027", date(2027, 3, 15)),
        ("Apply by 1st April 2027", date(2027, 4, 1)),
        ("Submission deadline – 30 Sept 2027", date(2027, 9, 30)),
        ("Cut-off date: 15.03.2027", date(2027, 3, 15)),
    ],
)
def test_deadline_formats_portals_actually_use(text, expected):
    deadline, rolling = extract_deadline(text)

    assert deadline == expected
    assert rolling is False


def test_unambiguous_us_format_is_read_month_first():
    """03/15 cannot be day-first, so it must be March 15."""
    deadline, _ = extract_deadline("Deadline: 03/15/2027")
    assert deadline == date(2027, 3, 15)


def test_ambiguous_numeric_date_resolves_day_first():
    """The configured portals are Indian, EU and UK, which write day-first."""
    deadline, _ = extract_deadline("Deadline: 05/03/2027")
    assert deadline == date(2027, 3, 5)


def test_two_digit_year_is_expanded_to_this_century():
    deadline, _ = extract_deadline("Deadline: 15/03/27")
    assert deadline == date(2027, 3, 15)


def test_latest_deadline_wins_when_several_are_listed():
    """Portals list a first-stage and a final deadline; the final one closes."""
    deadline, _ = extract_deadline(
        "Stage 1 deadline: 01 Feb 2027. Final submission deadline: 30 April 2027."
    )
    assert deadline == date(2027, 4, 30)


@pytest.mark.parametrize(
    "text",
    [
        "Applications are accepted on a rolling basis",
        "There is no deadline for this scheme",
        "Open until further notice",
        "Continuous submission is permitted",
        "Proposals accepted year round",
    ],
)
def test_rolling_deadlines_are_recognised(text):
    """Reading these as a date marks a permanently open scheme expired."""
    deadline, rolling = extract_deadline(text)

    assert rolling is True
    assert deadline is None
    assert is_rolling_deadline(text) is True


def test_impossible_date_is_rejected_not_coerced():
    deadline, _ = extract_deadline("Deadline: 31/02/2027")
    assert deadline is None


def test_date_without_a_deadline_label_is_ignored():
    """A page full of dates must not yield a false deadline."""
    deadline, rolling = extract_deadline(
        "Published on 10 January 2027. Last updated 12 January 2027."
    )

    assert deadline is None
    assert rolling is False


def test_empty_text_is_safe():
    assert extract_deadline("") == (None, False)


# --------------------------------------------------------------------------
# Funding extraction
# --------------------------------------------------------------------------


def test_indian_lakh_notation():
    """A naive parser reads 'Rs. 50 lakh' as fifty."""
    low, high, currency = extract_funding_range("Grant of up to Rs. 50 lakh per startup")

    assert high == D("5000000")
    assert currency == "INR"


def test_indian_crore_notation():
    low, high, currency = extract_funding_range("Maximum of \u20b92 crore")

    assert high == D("20000000")
    assert currency == "INR"


def test_dollar_range():
    low, high, currency = extract_funding_range("Between $100,000 and $500,000")

    assert low == D("100000")
    assert high == D("500000")
    assert currency == "USD"


def test_scale_on_the_second_figure_only():
    """'10 to 50 lakh' means 10 lakh to 50 lakh, not 10 to 5,000,000."""
    low, high, _ = extract_funding_range("Awards of 10 to 50 lakh are available")

    assert low == D("1000000")
    assert high == D("5000000")


def test_reversed_range_is_normalised():
    low, high, _ = extract_funding_range("From $500,000 to $100,000")

    assert low == D("100000")
    assert high == D("500000")


def test_million_notation():
    _, high, currency = extract_funding_range("Up to \u20ac2 million available")

    assert high == D("2000000")
    assert currency == "EUR"


def test_no_amount_returns_none():
    low, high, _ = extract_funding_range("Funding details will be announced later")

    assert low is None
    assert high is None


# --------------------------------------------------------------------------
# TRL extraction
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Applicants must be at TRL 4 to 7", (4, 7)),
        ("TRL: 6", (6, 6)),
        ("Minimum TRL 6 required", (6, None)),
        ("Projects at TRL 7-9", (7, 9)),
        ("No readiness requirement stated", (None, None)),
    ],
)
def test_trl_extraction(text, expected):
    assert extract_trl_range(text) == expected


def test_out_of_range_trl_is_rejected():
    """TRL runs 1-9; anything else is a different number that matched."""
    assert extract_trl_range("TRL 0") == (None, None)


# --------------------------------------------------------------------------
# Page parsing
# --------------------------------------------------------------------------


def test_parse_reports_what_it_could_not_determine():
    """A grant whose requirements could not be read must say so."""
    grant = parse_grant_page(
        name="Mystery Scheme",
        source_url="https://example.gov/scheme",
        text="This scheme supports innovation.",
    )

    assert grant.needs_review is True
    assert "deadline" in grant.unresolved
    assert "funding_amount" in grant.unresolved
    assert grant.has_usable_deadline is False


def test_parse_extracts_a_complete_page():
    grant = parse_grant_page(
        name="DeepTech Prototype Grant",
        source_url="https://dst.gov.in/prototype",
        country="india",
        text=(
            "DeepTech Prototype Grant supports drone and robotics ventures. "
            "Funding of up to Rs. 50 lakh is available. "
            "Applicants must be at TRL 4 to 7. "
            "Application deadline: 30 April 2027. "
            "Eligibility: Indian-registered startups incorporated within the "
            "last seven years with a working prototype."
        ),
        known_sectors=["drone", "robotics", "fintech"],
    )

    assert grant.deadline == date(2027, 4, 30)
    assert grant.funding_max == D("5000000")
    assert grant.trl_min == 4 and grant.trl_max == 7
    assert set(grant.sectors) == {"drone", "robotics"}
    assert "Indian-registered startups" in grant.eligibility
    assert grant.needs_review is False


# --------------------------------------------------------------------------
# Urgency
# --------------------------------------------------------------------------


def _grant(**kw) -> ExtractedGrant:
    return ExtractedGrant(
        name=kw.pop("name", "Test Grant"),
        source_url=kw.pop("source_url", "https://example.gov/g"),
        **kw,
    )


@pytest.mark.parametrize(
    ("days", "expected"),
    [
        (-1, Urgency.EXPIRED),
        (3, Urgency.CRITICAL),
        (14, Urgency.URGENT),
        (45, Urgency.SOON),
        (200, Urgency.COMFORTABLE),
    ],
)
def test_deadline_urgency(days, expected):
    today = date(2027, 1, 1)
    grant = _grant(deadline=today + timedelta(days=days))

    assert deadline_urgency(grant, as_of=today) == expected


def test_rolling_grants_are_never_urgent():
    assert deadline_urgency(_grant(is_rolling=True)) == Urgency.ROLLING


def test_unknown_deadline_is_not_comfortable():
    """Unknown must prompt a check, not look like plenty of time."""
    urgency = deadline_urgency(_grant(deadline=None))

    assert urgency == Urgency.UNKNOWN
    assert urgency != Urgency.COMFORTABLE
    assert urgency.is_actionable is True


# --------------------------------------------------------------------------
# Eligibility
# --------------------------------------------------------------------------


AERORA = CompanyEligibility(
    country="india",
    sectors=("drone", "robotics", "ai"),
    trl_level=6,
    minimum_useful_amount=D("1000000"),
    currency="INR",
)


def test_wrong_country_is_a_blocker_not_a_low_score():
    """The most common wasted application."""
    grant = _grant(country="usa", deadline=date(2099, 1, 1))

    result = assess_grant(grant, AERORA)

    assert result.is_eligible is False
    assert any("usa" in b.lower() for b in result.blockers)


def test_trl_below_the_band_is_a_blocker():
    grant = _grant(country="india", trl_min=8, trl_max=9, deadline=date(2099, 1, 1))

    result = assess_grant(grant, AERORA)

    assert result.is_eligible is False
    assert any("TRL 8+" in b for b in result.blockers)


def test_trl_above_the_band_is_also_a_blocker():
    """Past the intended stage is just as disqualifying as short of it."""
    grant = _grant(country="india", trl_min=1, trl_max=3, deadline=date(2099, 1, 1))

    result = assess_grant(grant, AERORA)

    assert result.is_eligible is False
    assert any("past the intended stage" in b for b in result.blockers)


def test_award_below_the_useful_threshold_is_a_blocker():
    """Application effort would exceed the benefit."""
    grant = _grant(
        country="india",
        funding_max=D("50000"),
        currency="INR",
        deadline=date(2099, 1, 1),
    )

    result = assess_grant(grant, AERORA)

    assert result.is_eligible is False
    assert any("below the" in b for b in result.blockers)


def test_expired_grant_is_a_blocker():
    grant = _grant(country="india", deadline=date(2020, 1, 1))

    result = assess_grant(grant, AERORA)

    assert result.is_eligible is False
    assert result.is_worth_pursuing is False


def test_missing_trl_band_is_a_warning_not_a_pass():
    """An unread requirement must never be treated as satisfied."""
    grant = _grant(country="india", deadline=date(2099, 1, 1))

    result = assess_grant(grant, AERORA)

    assert result.is_eligible is True
    assert any("does not state a TRL band" in w for w in result.warnings)


def test_foreign_currency_is_flagged_rather_than_converted():
    """A stale exchange rate is worse than an explicit unknown."""
    grant = _grant(
        country="india",
        funding_max=D("100000"),
        currency="USD",
        deadline=date(2099, 1, 1),
    )

    result = assess_grant(grant, AERORA)

    assert result.is_eligible is True
    assert any("compare manually" in w for w in result.warnings)


def test_good_match_scores_well_and_is_pursuable():
    grant = _grant(
        country="india",
        sectors=("drone", "robotics"),
        trl_min=4,
        trl_max=7,
        funding_max=D("5000000"),
        currency="INR",
        deadline=date(2027, 6, 1),
    )

    result = assess_grant(grant, AERORA, as_of=date(2027, 1, 1))

    assert result.is_worth_pursuing is True
    assert result.score >= 80
    assert set(result.matched_sectors) == {"drone", "robotics"}


def test_critical_deadline_warns_about_application_time():
    grant = _grant(country="india", deadline=date(2027, 1, 5))

    result = assess_grant(grant, AERORA, as_of=date(2027, 1, 1))

    assert result.urgency == Urgency.CRITICAL
    assert any("takes longer" in w for w in result.warnings)


def test_result_renders_blockers_and_checks():
    grant = _grant(country="usa", deadline=date(2099, 1, 1))
    rendered = assess_grant(grant, AERORA).render()

    assert "BLOCKER" in rendered


# --------------------------------------------------------------------------
# Ranking
# --------------------------------------------------------------------------


def test_ranking_puts_closing_soon_ahead_of_higher_scoring():
    """A perfect match closing yesterday is worth nothing."""
    today = date(2027, 1, 1)
    closing_soon = _grant(name="Closing Soon", country="india", deadline=today + timedelta(days=5))
    comfortable = _grant(
        name="Comfortable",
        country="india",
        sectors=("drone", "robotics"),
        trl_min=4,
        trl_max=7,
        funding_max=D("5000000"),
        currency="INR",
        deadline=today + timedelta(days=200),
    )

    ranked = rank_grants([comfortable, closing_soon], AERORA, as_of=today)

    assert ranked[0].grant.name == "Closing Soon"
    assert ranked[1].score > ranked[0].score


def test_ranking_excludes_ineligible_by_default():
    today = date(2027, 1, 1)
    grants = [
        _grant(name="Foreign", country="usa", deadline=date(2099, 1, 1)),
        _grant(name="Open", country="india", deadline=date(2099, 1, 1)),
    ]

    assert [r.grant.name for r in rank_grants(grants, AERORA, as_of=today)] == ["Open"]

    everything = rank_grants(grants, AERORA, as_of=today, include_ineligible=True)
    assert len(everything) == 2


# --------------------------------------------------------------------------
# Discovery: link filtering and robots
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "href", "expected"),
    [
        ("Prototype Grant 2027", "/schemes/proto", True),
        ("Call for Proposals", "/calls/1", True),
        ("Innovation Funding Scheme", "/funding", True),
        ("Login", "/login", False),
        ("Privacy Policy", "/privacy", False),
        ("Grant Guidelines", "/docs/guide.pdf", True),
        ("Grant Archive", "/archive/2019", False),
        ("Application Form", "/form.docx", False),
        ("Contact us about grants", "/contact", False),
        ("Grants", "mailto:a@b.gov", False),
    ],
)
def test_grant_link_filtering(text, href, expected):
    assert looks_like_grant_link(text, href) is expected


class StubFetcher:
    def __init__(self, pages: dict[str, tuple[str, str]]):
        self.pages = pages
        self.requested: list[str] = []

    async def fetch(self, url):
        self.requested.append(url)
        return self.pages.get(url)


async def test_discovery_extracts_grants_from_a_portal():
    listing = (
        '<a href="/schemes/proto">Prototype Grant</a>'
        '<a href="/login">Login</a>'
        '<a href="/schemes/scale">Scale-up Funding</a>'
    )
    fetcher = StubFetcher(
        {
            "https://dst.gov.in": (listing, "listing"),
            "https://dst.gov.in/schemes/proto": (
                "",
                "Deadline: 30 April 2027. Up to Rs. 50 lakh. TRL 4 to 7.",
            ),
            "https://dst.gov.in/schemes/scale": (
                "",
                "Applications on a rolling basis. Up to Rs. 2 crore.",
            ),
        }
    )

    service = GrantDiscoveryService(
        fetcher, budget=CrawlBudget(min_interval_seconds=0), respect_robots=False
    )
    result = await service.discover(portals={"india": ["dst.gov.in"]})

    assert len(result.grants) == 2
    assert "https://dst.gov.in/login" not in fetcher.requested
    names = {g.name for g in result.grants}
    assert "Prototype Grant" in names


async def test_discovery_deduplicates_across_portals():
    """The same scheme is often listed on several government sites."""
    listing = '<a href="https://dst.gov.in/schemes/proto">Prototype Grant</a>'
    fetcher = StubFetcher(
        {
            "https://dst.gov.in": (listing, "x"),
            "https://dst.gov.in/schemes/proto": ("", "Deadline: 01 May 2027"),
        }
    )

    service = GrantDiscoveryService(
        fetcher, budget=CrawlBudget(min_interval_seconds=0), respect_robots=False
    )
    result = await service.discover(portals={"india": ["dst.gov.in", "dst.gov.in"]})

    assert len(result.grants) == 1
    assert result.duplicates_skipped >= 1


async def test_discovery_respects_the_page_budget():
    """An unbounded crawl of a funding portal looks like an attack."""
    links = "".join(f'<a href="/g{i}">Grant {i}</a>' for i in range(50))
    pages = {"https://x.gov": (links, "listing")}
    for i in range(50):
        pages[f"https://x.gov/g{i}"] = ("", "Deadline: 01 May 2027")

    fetcher = StubFetcher(pages)
    service = GrantDiscoveryService(
        fetcher,
        budget=CrawlBudget(max_pages_per_portal=5, min_interval_seconds=0),
        respect_robots=False,
    )
    result = await service.discover(portals={"india": ["x.gov"]})

    assert len(result.grants) == 5


async def test_discovery_honours_robots_disallow():
    async def fetch_robots(url):
        return "User-agent: *\nDisallow: /schemes/"

    listing = '<a href="/schemes/proto">Prototype Grant</a>'
    fetcher = StubFetcher(
        {
            "https://blocked.gov": (listing, "listing"),
            "https://blocked.gov/schemes/proto": ("", "Deadline: 01 May 2027"),
        }
    )
    robots = RobotsCache(user_agent="TestBot", fetch_text=fetch_robots)

    service = GrantDiscoveryService(
        fetcher, robots=robots, budget=CrawlBudget(min_interval_seconds=0)
    )
    result = await service.discover(portals={"india": ["blocked.gov"]})

    assert result.grants == []
    assert result.robots_blocked >= 1


async def test_unreachable_robots_allows_the_crawl():
    """An unreachable robots.txt is not a prohibition."""

    async def fetch_robots(url):
        raise OSError("connection refused")

    fetcher = StubFetcher(
        {
            "https://open.gov": ('<a href="/g1">Grant One</a>', "listing"),
            "https://open.gov/g1": ("", "Deadline: 01 May 2027"),
        }
    )
    robots = RobotsCache(user_agent="TestBot", fetch_text=fetch_robots)

    service = GrantDiscoveryService(
        fetcher, robots=robots, budget=CrawlBudget(min_interval_seconds=0)
    )
    result = await service.discover(portals={"india": ["open.gov"]})

    assert len(result.grants) == 1


async def test_discovery_reports_errors_without_failing():
    fetcher = StubFetcher({})  # every fetch returns None

    service = GrantDiscoveryService(
        fetcher, budget=CrawlBudget(min_interval_seconds=0), respect_robots=False
    )
    result = await service.discover(portals={"india": ["missing.gov"]})

    assert result.grants == []
    assert result.errors
    assert "missing.gov" in result.render() or "0 grants" in result.render()


async def test_offsite_links_are_not_followed():
    """Another portal is reached on its own terms, not followed from here."""
    listing = '<a href="https://other.gov/g1">External Grant</a>'
    fetcher = StubFetcher({"https://a.gov": (listing, "listing")})

    service = GrantDiscoveryService(
        fetcher, budget=CrawlBudget(min_interval_seconds=0), respect_robots=False
    )
    result = await service.discover(portals={"india": ["a.gov"]})

    assert result.grants == []
    assert "https://other.gov/g1" not in fetcher.requested


def test_a_trl_range_that_repeats_the_word():
    assert extract_trl_range("Open to projects at TRL 4 to TRL 7") == (4, 7)
