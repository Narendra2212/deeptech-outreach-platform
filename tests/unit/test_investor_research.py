"""Tests for investor discovery, profiles and contact enrichment.

The enrichment tests focus on the confirmed-versus-inferred boundary, since
collapsing it is how a guessed address becomes a real send.
"""

from decimal import Decimal
from pathlib import Path

import pytest

from src.config.constants import InvestmentStage, RoundStatus
from src.database.models import FundraisingRound
from src.investors.enrichment import (
    ContactEnrichmentService,
    ContactTier,
    SourceType,
    infer_email_patterns,
)
from src.investors.enrichment.contacts import extract_public_emails, is_role_account
from src.investors.research import (
    CompanyProfile,
    InvestorDiscoveryService,
    company_profile_from_round,
)
from src.investors.research.profiles import FundCandidate

D = Decimal


class StubSearch:
    """Stands in for SearchEngineManager, recording the queries it received."""

    def __init__(self, results):
        self.results = results
        self.queries: list[str] = []

    async def search_multiple(self, queries, num_results=10):
        self.queries = list(queries)
        return self.results


class Result:
    def __init__(self, url, title, rank=1):
        self.url = url
        self.title = title
        self.rank = rank


def _profile(**kw) -> CompanyProfile:
    return CompanyProfile(
        company_name=kw.pop("company_name", "Aerora Dynamics"),
        one_line_thesis="Autonomous industrial inspection drones",
        sector=kw.pop("sector", ("drone", "ai")),
        stage=kw.pop("stage", "seed"),
        geo=kw.pop("geo", ("india",)),
        business_model="B2B SaaS plus hardware",
        check_size_min=D("200000"),
        check_size_max=D("1500000"),
        **kw,
    )


# --------------------------------------------------------------------------
# Skill pack import
# --------------------------------------------------------------------------


def test_vc_skill_pack_and_schemas_imported():
    from src.ai_engine.skills.registry import SKILLS_ROOT

    root = SKILLS_ROOT / "investor_research"
    skills = {p.parent.name for p in root.rglob("SKILL.md")}

    assert {
        "clarify-thesis",
        "find-vcs",
        "map-investors",
        "enrich-vc-contacts",
        "score-vc-fit",
        "draft-investor-outreach",
    } <= skills
    assert len(list((root / "schemas").glob("*.schema.json"))) == 6
    assert Path("licenses/third_party/vc-fundraising-skill-LICENSE.txt").is_file()


# --------------------------------------------------------------------------
# Company profile
# --------------------------------------------------------------------------


def test_profile_builds_discovery_queries():
    queries = _profile().search_queries()

    assert any("drone" in q and "seed" in q for q in queries)
    assert any("india" in q for q in queries)
    # Deduplicated.
    assert len(queries) == len(set(queries))


def test_profile_translates_stage_for_upstream_schema():
    """Our enum uses underscores; the upstream schema uses hyphens."""
    payload = _profile(stage="pre_seed").as_dict()
    assert payload["stage"] == "pre-seed"


def test_profile_completeness_is_explicit():
    assert _profile().is_complete is True
    assert _profile(sector=()).is_complete is False


def test_profile_from_round_flags_missing_cheque_bounds():
    """Scoring silently returns zero without them, so say so up front."""
    fundraising_round = FundraisingRound(
        name="Seed",
        stage=InvestmentStage.SEED,
        status=RoundStatus.ACTIVE,
        target_amount=D("50000000"),
        minimum_check=None,
        maximum_check=None,
        currency="INR",
    )

    profile = company_profile_from_round(
        fundraising_round,
        company_name="Aerora Dynamics",
        sector=["drone"],
        geo=["india"],
        business_model="B2B",
    )

    assert any("cheque-size bounds" in q for q in profile.open_questions)


def test_profile_reads_bounds_from_the_round():
    fundraising_round = FundraisingRound(
        name="Seed",
        stage=InvestmentStage.SEED,
        status=RoundStatus.ACTIVE,
        target_amount=D("50000000"),
        minimum_check=D("200000"),
        maximum_check=D("1500000"),
        currency="INR",
        thesis="Drones",
    )

    profile = company_profile_from_round(
        fundraising_round,
        company_name="Aerora",
        sector=["drone"],
        geo=["india"],
        business_model="B2B",
    )

    assert profile.check_size_min == D("200000")
    assert profile.one_line_thesis == "Drones"
    assert profile.open_questions == ()


# --------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------


async def test_discovery_builds_candidates_with_sources():
    search = StubSearch(
        [
            Result("https://acmeventures.com/about", "Acme Ventures | Seed robotics"),
            Result("https://acmeventures.com/team", "Acme Ventures — Team"),
            Result("https://boltcapital.in/", "Bolt Capital: India deeptech"),
        ]
    )

    result = await InvestorDiscoveryService(search).discover(_profile())

    names = {c.fund_name for c in result.candidates}
    assert "Acme Ventures" in names
    assert "Bolt Capital" in names
    acme = next(c for c in result.candidates if c.fund_name == "Acme Ventures")
    assert len(acme.source_urls) == 2
    assert acme.is_evidenced


async def test_discovery_skips_aggregators():
    """A LinkedIn page is not a fund's own source."""
    search = StubSearch(
        [
            Result("https://www.linkedin.com/company/acme", "Acme Ventures"),
            Result("https://crunchbase.com/organization/acme", "Acme Ventures"),
            Result("https://acmeventures.com/", "Acme Ventures"),
        ]
    )

    result = await InvestorDiscoveryService(search).discover(_profile())

    assert result.skipped_aggregators == 2
    assert len(result.candidates) == 1


async def test_discovery_deduplicates_name_variants():
    search = StubSearch(
        [
            Result("https://acme.com/a", "Acme Ventures"),
            Result("https://acme.com/b", "Acme Capital Partners LLP"),
        ]
    )

    result = await InvestorDiscoveryService(search).discover(_profile())

    # Both normalise to "acme" once suffixes are stripped.
    assert len(result.candidates) == 1


async def test_discovery_caps_query_count():
    """Fan-out across sectors and geographies could issue dozens of searches."""
    search = StubSearch([])
    profile = _profile(sector=("a", "b", "c", "d"), geo=("x", "y", "z"))

    await InvestorDiscoveryService(search).discover(profile, max_queries=5)

    assert len(search.queries) == 5


async def test_discovery_handles_no_results():
    result = await InvestorDiscoveryService(StubSearch([])).discover(_profile())

    assert result.candidates == []
    assert result.evidenced_count == 0


def test_candidates_rank_by_evidence():
    weak = FundCandidate(fund_id="w", fund_name="Weak", source_urls=())
    strong = FundCandidate(
        fund_id="s",
        fund_name="Strong",
        website="https://s.com",
        source_urls=("https://s.com/a", "https://s.com/b"),
    )

    ranked = InvestorDiscoveryService.rank([weak, strong])

    assert ranked[0].fund_name == "Strong"


def test_candidate_feeds_the_scoring_function():
    from src.investors.scoring import score_investor_fit

    candidate = FundCandidate(
        fund_id="acme",
        fund_name="Acme",
        sectors=("drone",),
        stages=("seed",),
        geographies=("india",),
        check_size_min=D("250000"),
        check_size_max=D("1000000"),
        source_urls=("https://acme.com",),
    )

    result = score_investor_fit(
        candidate.to_scoring_input(),
        {
            "sectors": ["drone"],
            "stage": "seed",
            "country": "india",
            "minimum_check": D("200000"),
            "maximum_check": D("1500000"),
        },
    )

    points = {c.key: c.points for c in result.contributions}
    assert all(points[k] for k in ("drones_robotics", "stage", "geography", "check_size"))


# --------------------------------------------------------------------------
# Enrichment: the provenance boundary
# --------------------------------------------------------------------------


def test_published_address_is_confirmed():
    service = ContactEnrichmentService()

    contact = service.from_public_page(
        fund_id="acme",
        name="Asha Rao",
        title="Partner",
        firm="Acme Ventures",
        page_text="Reach Asha at asha.rao@acme.com for seed deals.",
        page_url="https://acme.com/team",
        domain="acme.com",
    )

    assert contact.source_type == SourceType.PUBLIC
    assert contact.contact_tier == ContactTier.CONFIRMED
    assert contact.work_email == "asha.rao@acme.com"
    assert contact.may_contact() is True


def test_inferred_address_is_never_confirmed():
    service = ContactEnrichmentService()

    contact = service.infer(
        fund_id="acme",
        name="Asha Rao",
        title="Partner",
        firm="Acme",
        domain="acme.com",
    )

    assert contact.source_type == SourceType.PROBABILISTIC
    assert contact.contact_tier == ContactTier.INFERRED
    assert contact.work_email == "asha@acme.com"


def test_inferred_address_is_not_contactable_by_default():
    """The control that stops a guess becoming a send."""
    contact = ContactEnrichmentService().infer(
        fund_id="acme",
        name="Asha Rao",
        title="Partner",
        firm="Acme",
        domain="acme.com",
    )

    assert contact.may_contact() is False
    assert contact.may_contact(allow_inferred=True) is True


def test_inference_can_be_disabled_entirely():
    service = ContactEnrichmentService(allow_inference=False)

    contact = service.infer(
        fund_id="acme",
        name="Asha Rao",
        title="Partner",
        firm="Acme",
        domain="acme.com",
    )

    assert contact.contact_tier == ContactTier.NOT_FOUND
    assert contact.work_email is None


def test_public_page_without_an_address_does_not_fall_back_to_inference():
    service = ContactEnrichmentService()

    contact = service.from_public_page(
        fund_id="acme",
        name="Asha Rao",
        title="Partner",
        firm="Acme",
        page_text="No contact details on this page.",
        page_url="https://acme.com/team",
        domain="acme.com",
    )

    assert contact.contact_tier == ContactTier.NOT_FOUND
    assert contact.may_contact() is False


def test_role_mailbox_is_flagged_and_not_contactable():
    service = ContactEnrichmentService()

    contact = service.from_public_page(
        fund_id="acme",
        name="Asha Rao",
        title="Partner",
        firm="Acme",
        page_text="General enquiries: info@acme.com",
        page_url="https://acme.com/contact",
        domain="acme.com",
    )

    assert contact.is_role_account is True
    assert contact.may_contact() is False


def test_best_match_picks_the_right_person():
    service = ContactEnrichmentService()

    contact = service.from_public_page(
        fund_id="acme",
        name="Asha Rao",
        title="Partner",
        firm="Acme",
        page_text="dev.patel@acme.com asha.rao@acme.com priya@acme.com",
        page_url="https://acme.com/team",
        domain="acme.com",
    )

    assert contact.work_email == "asha.rao@acme.com"


def test_extraction_is_scoped_to_the_firm_domain():
    """A fund page lists portfolio-company addresses too."""
    found = extract_public_emails("asha@acme.com founder@portfolioco.io", domain="acme.com")
    assert found == ["asha@acme.com"]


@pytest.mark.parametrize(
    ("address", "expected"),
    [("info@a.com", True), ("hello@a.com", True), ("asha.rao@a.com", False)],
)
def test_role_account_detection(address, expected):
    assert is_role_account(address) is expected


def test_pattern_inference_orders_by_likelihood():
    patterns = infer_email_patterns("Asha Rao", "acme.com")

    assert patterns[0] == "asha@acme.com"
    assert "asha.rao@acme.com" in patterns
    assert "arao@acme.com" in patterns
    assert len(patterns) == len(set(patterns))


def test_pattern_inference_handles_single_names():
    assert infer_email_patterns("Asha", "acme.com") == ["asha@acme.com"]
    assert infer_email_patterns("", "acme.com") == []


def test_confidence_is_lower_for_inferred_than_confirmed():
    service = ContactEnrichmentService()
    confirmed = service.from_public_page(
        fund_id="a",
        name="Asha Rao",
        title="P",
        firm="Acme",
        page_text="asha.rao@acme.com",
        page_url="u",
        domain="acme.com",
    )
    inferred = service.infer(
        fund_id="a", name="Asha Rao", title="P", firm="Acme", domain="acme.com"
    )

    assert confirmed.email_confidence > inferred.email_confidence


def test_contactable_filter_respects_the_tier():
    service = ContactEnrichmentService()
    contacts = [
        service.from_public_page(
            fund_id="a",
            name="Asha Rao",
            title="P",
            firm="Acme",
            page_text="asha.rao@acme.com",
            page_url="u",
            domain="acme.com",
        ),
        service.infer(fund_id="b", name="Dev Patel", title="P", firm="Bolt", domain="bolt.in"),
        service.not_found(fund_id="c", name="X", title="P", firm="C"),
    ]

    assert len(ContactEnrichmentService.contactable(contacts)) == 1
    assert len(ContactEnrichmentService.contactable(contacts, allow_inferred=True)) == 2


def test_contact_serialises_with_provenance():
    payload = (
        ContactEnrichmentService()
        .infer(
            fund_id="acme",
            name="Asha Rao",
            title="Partner",
            firm="Acme",
            domain="acme.com",
        )
        .as_dict()
    )

    assert payload["source_type"] == SourceType.PROBABILISTIC
    assert payload["contact_tier"] == ContactTier.INFERRED
    assert payload["email_confidence"] == "0.40"
