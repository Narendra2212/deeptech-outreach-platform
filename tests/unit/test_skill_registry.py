"""Tests for the agent skill registry and the imported skill packs.

These cover both the registry logic and the integrity of the import itself: if a
skill file goes missing or its frontmatter breaks, an agent silently loses a
capability, so the counts and names are asserted explicitly.
"""

from pathlib import Path

import pytest

from src.ai_engine.skills import (
    RESTRICTED_SKILLS,
    SkillNotFoundError,
    SkillRegistry,
    get_registry,
    parse_skill_file,
)

# The 15 skills named in the engineering brief for Fundraising OS.
FUNDRAISING_SKILLS = {
    "raise-decision",
    "raise-context",
    "fundraising-plan",
    "investor-list",
    "warm-intro-map",
    "deck",
    "financial-projection",
    "pitch-rehearsal",
    "investor-brief",
    "outreach",
    "pipeline",
    "data-room",
    "investor-comms",
    "pace",
    "closing",
}

# 35 of the 36 CFO skills sit inside a category directory. `cfo-orchestrator`
# lives at the pack root because it is the router that dispatches to the rest,
# so it has no category of its own.
CFO_CATEGORIES = {
    "cash-treasury": 5,
    "financial-operations": 6,
    "financial-planning-analysis": 6,
    "fundraising-capital": 6,
    "reporting-compliance": 6,
    "strategic-advisory": 6,
}


@pytest.fixture(scope="module")
def registry() -> SkillRegistry:
    return get_registry()


# --------------------------------------------------------------------------
# Import integrity
# --------------------------------------------------------------------------


def test_all_packs_load(registry):
    assert set(registry.packs) == {
        "cfo",
        "fundraising",
        "investor_relations",
        "investor_research",
    }


def test_skill_counts_match_upstream(registry):
    """Counts are asserted so a dropped skill file fails the build."""
    assert len(registry.all_skills("fundraising")) == 15
    assert len(registry.all_skills("cfo")) == 36
    assert len(registry.all_skills("investor_research")) == 8
    assert len(registry.all_skills("investor_relations")) == 11
    assert len(registry.all_skills()) == 70


def test_all_fundraising_skills_present(registry):
    names = {s.name for s in registry.all_skills("fundraising")}
    assert names == FUNDRAISING_SKILLS


def test_cfo_category_structure_preserved(registry):
    """The upstream directory grouping drives the dependency graph's meaning."""
    counts: dict[str, int] = {}
    uncategorised = []
    for skill in registry.all_skills("cfo"):
        if skill.category is None:
            uncategorised.append(skill.name)
        else:
            counts[skill.category] = counts.get(skill.category, 0) + 1

    assert counts == CFO_CATEGORIES
    assert sum(counts.values()) == 35
    assert uncategorised == ["cfo-orchestrator"]


def test_fundraising_skills_are_uncategorised(registry):
    """Fundraising OS is flat, so no category should be invented."""
    assert all(s.category is None for s in registry.all_skills("fundraising"))


def test_every_skill_has_description_and_body(registry):
    for skill in registry.all_skills():
        assert skill.description, f"{skill.name} has no description"
        assert len(skill.body) > 200, f"{skill.name} body looks truncated"


def test_attribution_files_shipped():
    """MIT requires the notice to travel with the code."""
    from src.ai_engine.skills.registry import SKILLS_ROOT

    assert (SKILLS_ROOT / "fundraising" / "ATTRIBUTION.md").is_file()
    assert (SKILLS_ROOT / "cfo" / "ATTRIBUTION.md").is_file()
    assert Path("licenses/third_party/fundraising-os-LICENSE.txt").is_file()
    assert Path("licenses/third_party/crewm8-cfo-skills-LICENSE.txt").is_file()


def test_upstream_skill_graph_retained():
    from src.ai_engine.skills.registry import SKILLS_ROOT

    assert (SKILLS_ROOT / "cfo" / "SKILL_GRAPH.md").is_file()


# --------------------------------------------------------------------------
# Restricted skill gating
# --------------------------------------------------------------------------


def test_restricted_skills_are_exactly_payroll_and_tax(registry):
    assert {s.name for s in registry.restricted_skills()} == {
        "payroll-processing",
        "tax-compliance-management",
    }


def test_restricted_skills_excluded_from_active(registry):
    active = {s.name for s in registry.active_skills()}
    assert "payroll-processing" not in active
    assert "tax-compliance-management" not in active
    assert len(active) == 68


def test_restricted_skills_still_retrievable_as_reference(registry):
    """Gating must not delete knowledge, only withhold activation."""
    skill = registry.get("payroll-processing")
    assert skill.restricted is True
    assert skill.restriction_reason in RESTRICTED_SKILLS.values()
    assert len(skill.body) > 500


def test_restricted_instructions_carry_the_notice(registry):
    text = registry.get("tax-compliance-management").instructions()
    assert text.startswith("> RESTRICTED SKILL — NOT ACTIVE.")
    assert "reference knowledge" in text


def test_unrestricted_instructions_are_the_plain_body(registry):
    skill = registry.get("cash-monitoring")
    assert skill.restricted is False
    assert skill.instructions() == skill.body
    assert not skill.instructions().startswith(">")


def test_search_never_returns_restricted_skills(registry):
    for term in ("payroll", "tax", "compliance"):
        assert all(not s.restricted for s in registry.search(term))


# --------------------------------------------------------------------------
# Frontmatter parsing
# --------------------------------------------------------------------------


def test_rich_frontmatter_is_parsed(registry):
    skill = registry.get("cash-monitoring")

    assert skill.pack == "cfo"
    assert skill.category == "cash-treasury"
    assert skill.version == "2.0.0"
    assert skill.licence == "MIT"
    assert "burn-rate" in skill.tags
    assert "cash-forecasting" in skill.related_skills
    assert len(skill.inputs_required) == 4
    assert len(skill.deliverables) == 3


def test_parse_rejects_file_without_frontmatter(tmp_path):
    path = tmp_path / "SKILL.md"
    path.write_text("# No frontmatter here\n", encoding="utf-8")

    with pytest.raises(ValueError, match="no YAML frontmatter"):
        parse_skill_file(path, pack="test")


def test_parse_rejects_frontmatter_without_name(tmp_path):
    path = tmp_path / "SKILL.md"
    path.write_text("---\ndescription: nameless\n---\nBody\n", encoding="utf-8")

    with pytest.raises(ValueError, match="no 'name'"):
        parse_skill_file(path, pack="test")


def test_parse_accepts_scalar_where_a_list_is_expected(tmp_path):
    """Upstream frontmatter is inconsistent about scalar vs list."""
    path = tmp_path / "SKILL.md"
    path.write_text(
        "---\nname: solo\ndescription: d\ntags: single-tag\n---\nBody\n",
        encoding="utf-8",
    )

    skill = parse_skill_file(path, pack="test")
    assert skill.tags == ("single-tag",)


def test_malformed_skill_is_skipped_not_fatal(tmp_path):
    """One broken file must not take down the whole registry."""
    pack = tmp_path / "demo"
    (pack / "good").mkdir(parents=True)
    (pack / "bad").mkdir(parents=True)
    (pack / "good" / "SKILL.md").write_text(
        "---\nname: good\ndescription: fine\n---\nBody\n", encoding="utf-8"
    )
    (pack / "bad" / "SKILL.md").write_text("no frontmatter\n", encoding="utf-8")

    reg = SkillRegistry(root=tmp_path).load()

    assert [s.name for s in reg.all_skills()] == ["good"]


# --------------------------------------------------------------------------
# Lookup and graph
# --------------------------------------------------------------------------


def test_get_unknown_skill_raises(registry):
    with pytest.raises(SkillNotFoundError):
        registry.get("no-such-skill")


def test_unknown_pack_raises(registry):
    with pytest.raises(SkillNotFoundError):
        registry.pack("no-such-pack")


def test_search_matches_name_description_and_tags(registry):
    assert "cap-table-management" in {s.name for s in registry.search("cap table")}
    assert registry.search("") == ()


def test_search_can_be_scoped_to_a_pack(registry):
    results = registry.search("investor", pack="fundraising")
    assert results
    assert all(s.pack == "fundraising" for s in results)


def test_related_skills_resolve_to_objects(registry):
    related = {s.name for s in registry.related("cash-monitoring")}
    assert "cash-forecasting" in related
    assert "bank-reconciliation" in related


def test_dependency_graph_covers_all_skills_and_resolves(registry):
    graph = registry.dependency_graph()

    assert len(graph) == 70
    assert sum(len(v) for v in graph.values()) > 100

    known = set(graph)
    for name, edges in graph.items():
        for target in edges:
            assert target in known, f"{name} -> {target} does not resolve"


def test_manifest_is_serialisable_and_flags_restrictions(registry):
    manifest = registry.manifest()

    assert len(manifest) == 70
    restricted = [m for m in manifest if m["restricted"]]
    assert len(restricted) == 2
    assert all(m["restriction_reason"] for m in restricted)
    assert all(isinstance(m["tags"], list) for m in manifest)


def test_registry_is_cached_across_calls():
    assert get_registry() is get_registry()
