"""Shared pure-data Skills package (70 SKILL.md playbooks across 4 packs).

Accessible to both ``apps/agent_service`` (standalone microservice) and
core platform code with ZERO database/SQLAlchemy coupling.
"""

from packages.skills.loader import (
    RESTRICTED_SKILLS,
    SKILLS_ROOT,
    Skill,
    SkillManager,
    SkillNotFoundError,
    SkillPack,
    get_skill_manager,
    parse_skill_file,
)

__all__ = [
    "RESTRICTED_SKILLS",
    "SKILLS_ROOT",
    "Skill",
    "SkillManager",
    "SkillNotFoundError",
    "SkillPack",
    "get_skill_manager",
    "parse_skill_file",
]
