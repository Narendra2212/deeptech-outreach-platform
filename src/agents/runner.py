"""Running an agent: checks first, one transaction, a record whatever happens."""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.agents.base import Agent, Context, Report, Usage, cost_of
from src.agents.registry import AGENTS
from src.agents.tools import TOOLS
from src.ai_engine.agents.base import AgentRefusalError, LanguageModel
from src.ai_engine.agents.providers import RefusingModel
from src.config.constants import ReviewStatus
from src.config.settings import Settings
from src.core.audit import json_safe, record
from src.core.identity import Principal
from src.database.models import AgentRun
from src.database.types import utcnow
from src.integrations.gmail import GmailTransientError
from src.utils.logging import get_logger

logger = get_logger(__name__)

#: Failures that may pass by themselves. Everything else is reported at once.
_PASSING = (httpx.TransportError, GmailTransientError, ConnectionError)


def may_use(by: Principal, agent: Agent) -> bool:
    return by.can("agents.write") and all(by.can(TOOLS[t].needs) for t in agent.tools)


def may_read(by: Principal, run: AgentRun) -> bool:
    if run.area == "agents":
        # Its answer depends on what that person may see.
        return run.actor == by.name
    return run.area is not None and by.can(f"{run.area}.read")


async def run_agent(
    maker: async_sessionmaker,
    settings: Settings,
    by: Principal,
    key: str,
    values: dict[str, Any],
    *,
    model: LanguageModel | None = None,
    sender: str = "[your name]",
) -> tuple[AgentRun, Report | None]:
    """Run it as this person. A failure is recorded, and nothing it did is kept."""
    if key not in AGENTS:
        raise LookupError(f"No agent {key}")
    agent = AGENTS[key]
    by.require("agents.write")
    for name in agent.tools:
        by.require(TOOLS[name].needs)
    inputs = agent.read_inputs(values)
    if isinstance(model, RefusingModel) or not agent.writes_prose:
        model = None
    async with maker() as session:
        spent = 0
        if model is not None and (spent := await _tokens_today(session)) >= settings.agent_tokens:
            logger.warning("Agents reached the daily token limit", spent=spent)
            model = None
        run = AgentRun(
            agent_name=key, skill_name=", ".join(agent.skills) or "none", skill_pack="platform",
            actor=by.name, request=agent.what, output="", area=agent.area, state="running",
            inputs=json_safe(inputs.model_dump()), needs_review=False,
        )  # fmt: skip
        session.add(run)
        await session.commit()
        run_id = run.id
    over = spent >= settings.agent_tokens

    began, usage, used = time.monotonic(), Usage(), []
    result, error, attempt = None, None, 0
    while attempt <= agent.retries:
        attempt += 1
        try:
            async with asyncio.timeout(agent.seconds), maker() as session:
                ctx = Context(
                    session, by, settings, agent, TOOLS, model, sender=sender, usage=usage
                )
                used = ctx.used
                result = await agent.run(ctx, inputs)
                if over and agent.writes_prose:
                    result.warnings.append("The daily limit for the language model is used up")
                await session.commit()
            error = None
            break
        except _PASSING as exc:
            error = exc
            if attempt <= agent.retries:
                await asyncio.sleep(min(2**attempt, 8))
        except TimeoutError:
            error = AgentRefusalError(f"Stopped after {agent.seconds} seconds")
            break
        except Exception as exc:  # noqa: BLE001 - every failure must reach the record
            error = exc
            break

    async with maker() as session:
        run = await session.get(AgentRun, run_id)
        run.attempts, run.seconds = attempt, Decimal(f"{time.monotonic() - began:.2f}")
        run.tools_used = list(dict.fromkeys(used))
        run.model, run.tokens_in, run.tokens_out = usage.model, usage.tokens_in, usage.tokens_out
        run.cost = cost_of(usage, settings)
        if error is not None:
            run.state, run.error = "failed", _said(error)
        else:
            run.state = "succeeded"
            run.result = json_safe(result.model_dump())
            run.output = getattr(result, "text", None) or result.summary
            run.warnings = {"items": result.warnings}
            # A message has an approval of its own. Other prose is reviewed here.
            run.needs_review = (
                agent.writes_prose
                and not agent.approved_elsewhere
                and not getattr(result, "message_id", None)
            )
        record(session, by, f"agent.{run.state}", "agent_run", run.id, {"agent": {"to": key}})
        await session.commit()
        await session.refresh(run)
    if error is not None:
        logger.warning("Agent failed", agent=key, run_id=run_id, error=type(error).__name__)
        raise error
    return run, result


def _said(error: BaseException) -> str:
    from src.automation.service import said

    detail = getattr(error, "detail", None)
    return str(detail)[:2000] if detail else said(error)


async def _tokens_today(session: AsyncSession) -> int:
    return await session.scalar(
        select(func.coalesce(func.sum(AgentRun.tokens_in + AgentRun.tokens_out), 0)).where(
            AgentRun.created_at > utcnow() - timedelta(days=1),
            # Campaigns have a limit of their own.
            AgentRun.agent_name != "outreach",
        )
    )


async def review(session: AsyncSession, by: Principal, run: AgentRun, ok: bool, note: str) -> None:
    by.require("agents.approve")
    if not by.verified:
        raise AgentRefusalError("Reviewing needs a personal account; sign in as yourself")
    if run.state != "succeeded" or not run.needs_review:
        raise AgentRefusalError("There is nothing to review in this run")
    if run.review_status != ReviewStatus.DRAFT:
        raise AgentRefusalError("This was already reviewed")
    run.review_status = ReviewStatus.APPROVED if ok else ReviewStatus.REJECTED
    run.needs_review = False
    record(
        session, by, "agent.reviewed", "agent_run", run.id,
        {"review_status": {"to": run.review_status}}, note,
    )  # fmt: skip
