"""Base machinery for skill-running agents.

Design
------
Text generation is injected as a :class:`LanguageModel`, and every constraint
that matters is enforced in Python around it rather than asked for in a prompt.
A model cannot be relied upon to honour an instruction, so the guardrails here
do not depend on it doing so:

* a restricted skill is refused before any prompt is built;
* figures are computed by :mod:`src.finance` and passed in;
* output is persisted as a DRAFT record with the provenance of the figures it
  was given, so an unreviewed write-up cannot pass as cleared.

This keeps the model responsible for prose and the platform responsible for
facts.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol, runtime_checkable

from sqlalchemy.ext.asyncio import AsyncSession

from src.ai_engine.skills.context import SkillContext, build_skill_context
from src.ai_engine.skills.registry import SkillRegistry, get_registry
from src.config.constants import FinancialBasis, ReviewStatus
from src.database.models import AgentRun
from src.finance.service import FinancialService
from src.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "AgentRefusal",
    "LanguageModel",
    "SkillAgent",
    "SkillRunResult",
]


class AgentRefusal(RuntimeError):
    """Raised when an agent declines to run a skill.

    Carries the reason so a caller can surface it rather than retrying blindly.
    """


@runtime_checkable
class LanguageModel(Protocol):
    """Minimal text-generation interface.

    Deliberately narrow: an agent needs prose, not tool-calling or streaming.
    Keeping the surface this small means a provider, a stub, or a recorded
    fixture are interchangeable.
    """

    async def complete(self, prompt: str, *, system: str | None = None) -> str:
        """Return a completion for ``prompt``."""
        ...


@dataclass(frozen=True)
class SkillRunResult:
    """Outcome of running one skill."""

    skill_name: str
    output: str
    context: SkillContext
    run_id: int | None = None

    @property
    def used_figures(self) -> bool:
        return self.context.facts is not None

    @property
    def publishable(self) -> bool:
        """Whether the output could be used externally without further review.

        Always ``False`` on a fresh run: a new run is DRAFT by construction and
        requires explicit review. Provided so callers do not have to infer it.
        """
        return False


class SkillAgent:
    """Runs skills from one pack against verified platform data.

    Subclasses narrow the pack and supply the system prompt.
    """

    #: Skill pack this agent may draw from. Subclasses must set it.
    pack: str = ""

    #: Agent identifier recorded against each run.
    name: str = "skill-agent"

    #: Whether this agent requires a financial service. When true, a run
    #: without one is refused rather than proceeding with no figures.
    requires_financial_data: bool = False

    def __init__(
        self,
        model: LanguageModel,
        *,
        registry: SkillRegistry | None = None,
    ):
        if not self.pack:
            raise ValueError(f"{type(self).__name__} must define a skill pack")
        self.model = model
        self.registry = registry or get_registry()

    # -- prompt ----------------------------------------------------------

    def system_prompt(self) -> str:
        """System prompt applied to every run. Subclasses should override."""
        return (
            "You run a single, specific skill. Follow its instructions exactly. "
            "Use only the facts supplied to you."
        )

    # -- selection -------------------------------------------------------

    def available_skills(self) -> tuple[str, ...]:
        """Names of skills this agent may run, excluding restricted ones."""
        return tuple(s.name for s in self.registry.active_skills(self.pack))

    def select_skill(self, request: str) -> str | None:
        """Pick the best-matching active skill for a request.

        Matching is deterministic substring routing over name, description and
        tags, so selection is reproducible and auditable. It returns ``None``
        rather than guessing when nothing matches.
        """
        matches = self.registry.search(request, pack=self.pack)
        if matches:
            return matches[0].name

        # Fall back to individual words, longest first, so a multi-word request
        # that matches no phrase can still route on its most specific term.
        words = sorted(
            {w.strip(" ?.,:;").lower() for w in request.split() if len(w.strip()) > 4},
            key=len,
            reverse=True,
        )
        for word in words:
            found = self.registry.search(word, pack=self.pack)
            if found:
                return found[0].name
        return None

    # -- execution -------------------------------------------------------

    async def run(
        self,
        skill_name: str,
        request: str,
        *,
        actor: str,
        session: AsyncSession | None = None,
        service: FinancialService | None = None,
        opening_cash: Decimal | None = None,
        basis: FinancialBasis = FinancialBasis.ACTUAL,
        for_external_use: bool = False,
    ) -> SkillRunResult:
        """Run one skill and persist the result.

        Args:
            skill_name: Skill to run. Must be in this agent's pack and active.
            request: What the caller asked for.
            actor: Who initiated the run, recorded against it.
            session: Session used to persist the run. When omitted the run is
                returned but not recorded.
            service: Financial service supplying figures.
            opening_cash: Required whenever ``service`` is given.
            basis: Which financial basis to read.
            for_external_use: Restrict figures to approved actuals.

        Raises:
            AgentRefusal: If the skill is outside this agent's pack, restricted,
                or the agent requires financial data that was not supplied.
        """
        skill = self._resolve(skill_name)

        if self.requires_financial_data and service is None:
            raise AgentRefusal(
                f"{self.name} requires verified financial data. Supply a "
                f"FinancialService and opening_cash, or use a skill that needs "
                f"no company figures."
            )

        context = await build_skill_context(
            skill.name,
            service=service,
            opening_cash=opening_cash,
            basis=basis,
            for_external_use=for_external_use,
            registry=self.registry,
        )

        # Defensive: _resolve already rejects restricted skills, but the context
        # is the last point before a prompt is built, so check it there too.
        if not context.executable:
            raise AgentRefusal(
                f"Skill {skill.name!r} is restricted and must not be executed: "
                f"{skill.restriction_reason}"
            )

        prompt = self._build_prompt(context, request)
        output = await self.model.complete(prompt, system=self.system_prompt())

        run_id = None
        if session is not None:
            run_id = await self._record(
                session=session,
                skill=skill,
                request=request,
                output=output,
                context=context,
                actor=actor,
            )

        logger.info(
            "Skill run completed",
            agent=self.name,
            skill=skill.name,
            actor=actor,
            used_figures=context.facts is not None,
            run_id=run_id,
        )
        return SkillRunResult(
            skill_name=skill.name, output=output, context=context, run_id=run_id
        )

    def _resolve(self, skill_name: str):
        """Look up a skill and confirm this agent may run it."""
        from src.ai_engine.skills.registry import SkillNotFoundError

        try:
            skill = self.registry.get(skill_name)
        except SkillNotFoundError as exc:
            raise AgentRefusal(f"No skill named {skill_name!r}") from exc

        if skill.pack != self.pack:
            raise AgentRefusal(
                f"Skill {skill_name!r} belongs to the {skill.pack!r} pack; "
                f"{self.name} may only run skills from {self.pack!r}"
            )
        if skill.restricted:
            raise AgentRefusal(
                f"Skill {skill_name!r} is restricted and must not be executed: "
                f"{skill.restriction_reason}"
            )
        return skill

    @staticmethod
    def _build_prompt(context: SkillContext, request: str) -> str:
        """Assemble the user prompt: request first, then context and skill."""
        return f"REQUEST\n{request.strip()}\n\n{context.render()}"

    async def _record(
        self,
        *,
        session: AsyncSession,
        skill,
        request: str,
        output: str,
        context: SkillContext,
        actor: str,
    ) -> int:
        """Persist the run as a DRAFT platform record."""
        facts = context.facts
        run = AgentRun(
            agent_name=self.name,
            skill_name=skill.name,
            skill_pack=skill.pack,
            actor=actor,
            request=request,
            output=output,
            figures_used=dict(facts.figures) if facts else {},
            figures_month=facts.as_of_month if facts else None,
            figures_basis=facts.basis if facts else None,
            figures_approved=bool(facts and facts.approved_only),
            review_status=ReviewStatus.DRAFT,
            warnings={"items": list(context.warnings)},
        )
        session.add(run)
        await session.flush()
        return run.id
