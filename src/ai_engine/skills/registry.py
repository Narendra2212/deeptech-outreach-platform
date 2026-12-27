"""Agent skill registry.

Discovers, parses and serves the imported `SKILL.md` packs so agents can select
skills at runtime instead of having instructions hard-coded.

Three packs ship with the platform:

* ``fundraising`` — 15 skills from Kalibrio/fundraising-os (MIT)
* ``cfo`` — 36 skills from gokulsvision/crewm8-cfo-skills (MIT)
* ``investor_research`` — 8 skills from Overdrive-Consulting/vc-fundraising-skill (MIT)

See the `ATTRIBUTION.md` in each pack directory for provenance.

Safety model
------------
Some CFO skills describe workflows that must not run without professional
oversight. Those are marked :attr:`Skill.restricted` and are withheld from
:meth:`SkillRegistry.active_skills` unless explicitly unlocked, so an agent
cannot select them by accident. They remain readable as reference knowledge.

Skills never compute authoritative financial values. Anything a skill reports as
fact must come from :mod:`src.finance`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

from src.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "RESTRICTED_SKILLS",
    "Skill",
    "SkillNotFoundError",
    "SkillPack",
    "SkillRegistry",
    "get_registry",
]

# Shared zero-DB skill packs live in packages/skills/ so both the core platform
# and the decoupled apps/agent_service microservice load the exact same 70 SKILL.md files.
_SHARED_SKILLS_ROOT = Path(__file__).resolve().parents[3] / "packages" / "skills"
SKILLS_ROOT = _SHARED_SKILLS_ROOT if _SHARED_SKILLS_ROOT.is_dir() else Path(__file__).resolve().parent

#: Skills whose workflows require legal/accounting configuration and a
#: professional review process before activation. Keyed by skill name, valued by
#: the reason, which is surfaced to callers rather than hidden.
RESTRICTED_SKILLS: Mapping[str, str] = {
    "payroll-processing": (
        "Payroll execution requires payroll-provider configuration, statutory "
        "registration and professional review. Available as reference only."
    ),
    "tax-compliance-management": (
        "Tax filing requires jurisdiction configuration and a qualified "
        "accountant's review. Available as reference only."
    ),
}

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.DOTALL)


class SkillNotFoundError(KeyError):
    """Raised when a requested skill name is not in the registry."""


@dataclass(frozen=True)
class Skill:
    """One `SKILL.md` file: its metadata and its instruction body."""

    name: str
    description: str
    pack: str
    path: Path
    category: str | None = None
    version: str | None = None
    author: str | None = None
    licence: str | None = None
    tags: tuple[str, ...] = ()
    related_skills: tuple[str, ...] = ()
    inputs_required: tuple[str, ...] = ()
    deliverables: tuple[str, ...] = ()
    body: str = field(default="", repr=False)

    @property
    def restricted(self) -> bool:
        """Whether this skill is withheld from default agent selection."""
        return self.name in RESTRICTED_SKILLS

    @property
    def restriction_reason(self) -> str | None:
        """Why the skill is restricted, or ``None`` if it is not."""
        return RESTRICTED_SKILLS.get(self.name)

    def instructions(self) -> str:
        """The instruction text to hand to an agent.

        Restricted skills are prefixed with an explicit notice so the limitation
        travels with the content rather than living only in the registry.
        """
        if not self.restricted:
            return self.body
        return (
            f"> RESTRICTED SKILL — NOT ACTIVE.\n"
            f"> {self.restriction_reason}\n"
            f"> Treat the following as reference knowledge. Do not execute this "
            f"workflow or represent its output as an actioned result.\n\n"
            f"{self.body}"
        )


@dataclass(frozen=True)
class SkillPack:
    """A directory of related skills with shared provenance."""

    name: str
    root: Path
    skills: tuple[Skill, ...]

    def __len__(self) -> int:
        return len(self.skills)


def _as_tuple(value: object) -> tuple[str, ...]:
    """Coerce a frontmatter scalar or list into a tuple of strings."""
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, Iterable):
        return tuple(str(v) for v in value if v is not None)
    return (str(value),)


def parse_skill_file(path: Path, pack: str, category: str | None = None) -> Skill:
    """Parse one `SKILL.md` into a :class:`Skill`.

    Args:
        path: Path to the `SKILL.md` file.
        pack: Owning pack name.
        category: Sub-directory grouping, where the pack uses one.

    Raises:
        ValueError: If the file has no YAML frontmatter, or frontmatter without
            a ``name``. Both indicate a malformed import rather than a skill the
            registry may silently skip.
    """
    text = path.read_text(encoding="utf-8")
    match = _FRONTMATTER_RE.match(text)
    if match is None:
        raise ValueError(f"{path} has no YAML frontmatter block")

    raw, body = match.group(1), match.group(2)
    meta = yaml.safe_load(raw) or {}
    if not isinstance(meta, Mapping):
        raise ValueError(f"{path} frontmatter is not a mapping")

    name = meta.get("name")
    if not name:
        raise ValueError(f"{path} frontmatter has no 'name'")

    return Skill(
        name=str(name),
        description=str(meta.get("description", "")).strip(),
        pack=pack,
        path=path,
        category=category,
        version=(str(meta["version"]) if meta.get("version") else None),
        author=(str(meta["author"]) if meta.get("author") else None),
        licence=(str(meta["license"]) if meta.get("license") else None),
        tags=_as_tuple(meta.get("tags")),
        related_skills=_as_tuple(meta.get("related_skills")),
        inputs_required=_as_tuple(meta.get("inputs_required")),
        deliverables=_as_tuple(meta.get("deliverables")),
        body=body.strip(),
    )


class SkillRegistry:
    """Loads skill packs from disk and serves them to agents."""

    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root is not None else SKILLS_ROOT
        self._packs: dict[str, SkillPack] = {}
        self._by_name: dict[str, Skill] = {}

    def load(self) -> SkillRegistry:
        """Discover every pack beneath the registry root.

        A pack is any immediate sub-directory containing at least one
        `SKILL.md` at any depth. Returns ``self`` so construction and loading
        can be chained.
        """
        self._packs.clear()
        self._by_name.clear()

        for pack_dir in sorted(p for p in self.root.iterdir() if p.is_dir()):
            if pack_dir.name.startswith((".", "_")):
                continue

            skill_files = sorted(pack_dir.rglob("SKILL.md"))
            if not skill_files:
                continue

            skills: list[Skill] = []
            for skill_file in skill_files:
                category = self._category_for(skill_file, pack_dir)
                try:
                    skill = parse_skill_file(skill_file, pack_dir.name, category)
                except (ValueError, yaml.YAMLError) as exc:
                    # A malformed skill is a packaging defect. Skip it loudly
                    # rather than letting an agent silently lose a capability.
                    logger.error(
                        "Skipping malformed skill file",
                        path=str(skill_file),
                        error=str(exc),
                    )
                    continue

                if skill.name in self._by_name:
                    logger.warning(
                        "Duplicate skill name, keeping first occurrence",
                        skill=skill.name,
                        kept=str(self._by_name[skill.name].path),
                        ignored=str(skill_file),
                    )
                    continue

                skills.append(skill)
                self._by_name[skill.name] = skill

            self._packs[pack_dir.name] = SkillPack(
                name=pack_dir.name, root=pack_dir, skills=tuple(skills)
            )

        logger.info(
            "Skill registry loaded",
            packs=len(self._packs),
            skills=len(self._by_name),
            restricted=len([s for s in self._by_name.values() if s.restricted]),
        )
        return self

    @staticmethod
    def _category_for(skill_file: Path, pack_dir: Path) -> str | None:
        """Derive the category from the path between pack root and skill dir."""
        relative = skill_file.parent.relative_to(pack_dir)
        parts = relative.parts
        # <pack>/<skill>/SKILL.md -> no category
        # <pack>/<category>/<skill>/SKILL.md -> category
        return parts[0] if len(parts) > 1 else None

    # -- access ----------------------------------------------------------

    @property
    def packs(self) -> tuple[str, ...]:
        """Names of the loaded packs."""
        return tuple(self._packs)

    def pack(self, name: str) -> SkillPack:
        """Return one pack by name."""
        if name not in self._packs:
            raise SkillNotFoundError(f"No skill pack named {name!r}")
        return self._packs[name]

    def get(self, name: str) -> Skill:
        """Return one skill by name, restricted or not."""
        if name not in self._by_name:
            raise SkillNotFoundError(f"No skill named {name!r}")
        return self._by_name[name]

    def all_skills(self, pack: str | None = None) -> tuple[Skill, ...]:
        """Every skill, including restricted ones, optionally filtered by pack."""
        if pack is not None:
            return self.pack(pack).skills
        return tuple(sorted(self._by_name.values(), key=lambda s: s.name))

    def active_skills(self, pack: str | None = None) -> tuple[Skill, ...]:
        """Skills an agent may select by default, excluding restricted ones."""
        return tuple(s for s in self.all_skills(pack) if not s.restricted)

    def restricted_skills(self) -> tuple[Skill, ...]:
        """Skills withheld from default selection."""
        return tuple(s for s in self.all_skills() if s.restricted)

    def search(self, query: str, pack: str | None = None) -> tuple[Skill, ...]:
        """Find active skills matching a query across name, description and tags.

        Intended for routing an agent to candidate skills, so restricted skills
        are excluded. Matching is case-insensitive substring matching, ranked so
        that a hit on the skill's own name outranks a hit buried in another
        skill's description. Without that ranking, routing falls back to
        alphabetical order whenever two descriptions mention the same word, and
        "close the month" lands on ``draft-update`` instead of
        ``monthly-close``.
        """
        needle = query.strip().lower()
        if not needle:
            return ()

        exact: list[Skill] = []
        by_name: list[Skill] = []
        by_text: list[Skill] = []

        for skill in self.active_skills(pack):
            name = skill.name.lower()
            if name == needle:
                exact.append(skill)
            elif needle in name or needle in name.replace("-", " "):
                by_name.append(skill)
            elif needle in f"{skill.description} {' '.join(skill.tags)}".lower():
                by_text.append(skill)

        return tuple(exact + by_name + by_text)

    def related(self, name: str) -> tuple[Skill, ...]:
        """Resolve a skill's `related_skills` to Skill objects.

        Names that do not resolve are logged and omitted; upstream graphs
        reference skills that may not all be present in a given pack.
        """
        skill = self.get(name)
        resolved = []
        for related_name in skill.related_skills:
            try:
                resolved.append(self.get(related_name))
            except SkillNotFoundError:
                logger.debug("Unresolved related skill", skill=name, related=related_name)
        return tuple(resolved)

    def dependency_graph(self) -> dict[str, tuple[str, ...]]:
        """The skill graph as resolvable name -> related names.

        Only edges whose target exists in the registry are included, so the
        result is safe to traverse.
        """
        known = set(self._by_name)
        return {
            name: tuple(r for r in skill.related_skills if r in known)
            for name, skill in sorted(self._by_name.items())
        }

    def manifest(self) -> list[dict[str, object]]:
        """Serialisable inventory of every skill, for API exposure and audit."""
        return [
            {
                "name": s.name,
                "pack": s.pack,
                "category": s.category,
                "description": s.description,
                "version": s.version,
                "licence": s.licence,
                "tags": list(s.tags),
                "related_skills": list(s.related_skills),
                "inputs_required": list(s.inputs_required),
                "deliverables": list(s.deliverables),
                "restricted": s.restricted,
                "restriction_reason": s.restriction_reason,
            }
            for s in self.all_skills()
        ]


@lru_cache
def get_registry() -> SkillRegistry:
    """Return the process-wide loaded registry."""
    return SkillRegistry().load()
