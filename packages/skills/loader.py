"""Zero-DB SkillManager loading all SKILL.md packs, references, and JSON schemas.

Preserves all safety invariants from the original skill registry:
- Restricted skills (payroll-processing, tax-compliance-management) are hard-locked
  against execution and surfaced as reference-only with explicit warnings.
- Deterministic weighted skill routing (name >> tags >> description) with reproducible ties.
- Progressive disclosure: loads reference markdown & JSON schemas on demand.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)

SKILLS_ROOT = Path(__file__).resolve().parent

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

_STOPWORDS = frozenset(
    {
        "about", "and", "are", "can", "could", "does", "for", "from", "give",
        "have", "help", "how", "into", "need", "our", "please", "right",
        "should", "show", "tell", "that", "the", "their", "them", "then",
        "there", "this", "using", "we", "what", "when", "where", "which",
        "who", "why", "will", "with", "would", "you", "your", "now", "get",
        "make", "build", "run", "want",
    }
)


class SkillNotFoundError(KeyError):
    """Raised when a requested skill or pack is not in the registry."""


@dataclass(frozen=True)
class Skill:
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
        return self.name in RESTRICTED_SKILLS

    @property
    def restriction_reason(self) -> str | None:
        return RESTRICTED_SKILLS.get(self.name)

    def instructions(self) -> str:
        if not self.restricted:
            return self.body
        return (
            f"> RESTRICTED SKILL — NOT ACTIVE.\n"
            f"> {self.restriction_reason}\n"
            f"> Treat the following as reference knowledge. Do not execute this "
            f"workflow or represent its output as an actioned result.\n\n"
            f"{self.body}"
        )

    def list_references(self) -> list[str]:
        ref_dir = self.path.parent / "references"
        if not ref_dir.is_dir():
            return []
        return sorted(p.name for p in ref_dir.iterdir() if p.is_file())

    def read_reference(self, filename: str) -> str:
        ref_dir = (self.path.parent / "references").resolve()
        target = (ref_dir / filename).resolve()
        if ref_dir not in target.parents or not target.is_file():
            raise FileNotFoundError(f"Reference '{filename}' not found for skill '{self.name}'")
        return target.read_text(encoding="utf-8")


@dataclass(frozen=True)
class SkillPack:
    name: str
    root: Path
    skills: tuple[Skill, ...]

    def __len__(self) -> int:
        return len(self.skills)


def _as_tuple(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, Iterable):
        return tuple(str(v) for v in value if v is not None)
    return (str(value),)


def parse_skill_file(path: Path, pack: str, category: str | None = None) -> Skill:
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


class SkillManager:
    """Postiz-style manager discovering & serving all SKILL.md packs cleanly."""

    _NAME_WEIGHT = 10
    _TAG_WEIGHT = 3
    _DESCRIPTION_WEIGHT = 1

    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root is not None else SKILLS_ROOT
        self._packs: dict[str, SkillPack] = {}
        self._by_name: dict[str, Skill] = {}

    def load(self) -> SkillManager:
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
                relative = skill_file.parent.relative_to(pack_dir)
                category = relative.parts[0] if len(relative.parts) > 1 else None
                try:
                    skill = parse_skill_file(skill_file, pack_dir.name, category)
                except (ValueError, yaml.YAMLError) as exc:
                    logger.error("Skipping malformed skill file %s: %s", skill_file, exc)
                    continue
                if skill.name in self._by_name:
                    continue
                skills.append(skill)
                self._by_name[skill.name] = skill

            self._packs[pack_dir.name] = SkillPack(
                name=pack_dir.name, root=pack_dir, skills=tuple(skills)
            )
        return self

    @property
    def packs(self) -> tuple[str, ...]:
        return tuple(self._packs)

    def pack(self, name: str) -> SkillPack:
        if name not in self._packs:
            raise SkillNotFoundError(f"No skill pack named {name!r}")
        return self._packs[name]

    def get(self, name: str) -> Skill:
        if name not in self._by_name:
            raise SkillNotFoundError(f"No skill named {name!r}")
        return self._by_name[name]

    def all_skills(self, pack: str | None = None) -> tuple[Skill, ...]:
        if pack is not None:
            return self.pack(pack).skills
        return tuple(sorted(self._by_name.values(), key=lambda s: s.name))

    def active_skills(self, pack: str | None = None) -> tuple[Skill, ...]:
        return tuple(s for s in self.all_skills(pack) if not s.restricted)

    def restricted_skills(self) -> tuple[Skill, ...]:
        return tuple(s for s in self.all_skills() if s.restricted)

    def search(self, query: str, pack: str | None = None) -> tuple[Skill, ...]:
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

    def select_skill(self, request: str, *, packs: tuple[str, ...] | None = None) -> Skill | None:
        """Deterministically pick the highest-scoring active skill across allowed packs."""
        text = request.strip().lower()
        if not text:
            return None

        candidates: list[Skill] = []
        if packs:
            for p in packs:
                if p in self._packs:
                    candidates.extend(self.active_skills(p))
        else:
            candidates.extend(self.active_skills())

        # Exact phrase match on skill name wins immediately
        for skill in candidates:
            readable = skill.name.lower().replace("-", " ")
            if readable in text or text in readable:
                return skill

        words = {
            w.strip(" ?.,:;!\"'()")
            for w in text.split()
            if len(w.strip(" ?.,:;!\"'()")) > 2
        } - _STOPWORDS
        if not words:
            return None

        best: tuple[int, str, Skill] | None = None
        for skill in candidates:
            name_tokens = set(skill.name.lower().replace("-", " ").split())
            tag_tokens = set(" ".join(skill.tags).lower().replace("-", " ").split())
            desc_text = skill.description.lower()
            score = 0
            for w in words:
                if w in name_tokens:
                    score += self._NAME_WEIGHT
                if w in tag_tokens:
                    score += self._TAG_WEIGHT
                if w in desc_text:
                    score += self._DESCRIPTION_WEIGHT
            if score > 0:
                key = (score, skill.name)
                if best is None or key[0] > best[0] or (key[0] == best[0] and key[1] < best[1]):
                    best = (score, skill.name, skill)
        return best[2] if best else None

    def load_pack_schema(self, pack: str, schema_name: str) -> dict[str, Any]:
        """Load a JSON Schema bundled under ``<pack>/schemas/<schema_name>``."""
        pack_obj = self.pack(pack)
        schemas_dir = (pack_obj.root / "schemas").resolve()
        filename = schema_name if schema_name.endswith(".json") else f"{schema_name}.schema.json"
        target = (schemas_dir / filename).resolve()
        if schemas_dir not in target.parents or not target.is_file():
            raise FileNotFoundError(f"Schema '{schema_name}' not found in pack '{pack}'")
        return json.loads(target.read_text(encoding="utf-8"))

    def manifest(self, pack: str | None = None) -> list[dict[str, Any]]:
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
                "references": s.list_references(),
            }
            for s in self.all_skills(pack)
        ]


@lru_cache
def get_skill_manager() -> SkillManager:
    return SkillManager().load()
