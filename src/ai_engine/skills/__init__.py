"""Agent skill packs and the registry that serves them.

Skill content under `fundraising/` and `cfo/` is third-party, imported verbatim
under MIT licences. See the `ATTRIBUTION.md` in each pack directory.
"""

from src.ai_engine.skills.context import (
    FinancialFacts,
    SkillContext,
    build_skill_context,
)
from src.ai_engine.skills.registry import (
    RESTRICTED_SKILLS,
    Skill,
    SkillNotFoundError,
    SkillPack,
    SkillRegistry,
    get_registry,
    parse_skill_file,
)

__all__ = [
    "RESTRICTED_SKILLS",
    "FinancialFacts",
    "Skill",
    "SkillContext",
    "SkillNotFoundError",
    "SkillPack",
    "SkillRegistry",
    "build_skill_context",
    "get_registry",
    "parse_skill_file",
]
