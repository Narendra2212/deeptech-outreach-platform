"""The named agents: what each may do, running one, and reviewing what it wrote."""

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field
from sqlalchemy import and_, or_, select

from src.agents.base import Agent
from src.agents.choices import choices
from src.agents.registry import AGENTS
from src.agents.runner import may_read, may_use, review, run_agent
from src.agents.tools import TOOLS
from src.ai_engine.agents.providers import get_default_model
from src.config.settings import get_settings
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.common import (
    In,
    Limit,
    Offset,
    find,
    out,
    page,
    refusals,
    sender_name,
)
from src.database.models import AgentRun

router = APIRouter(prefix="/api/agents", tags=["agents"])


class RunIn(In):
    inputs: dict[str, Any] = Field(default_factory=dict)


class ReviewIn(In):
    approve: bool
    note: Annotated[str, Field(min_length=3, max_length=2000)]


def _fields(agent: Agent) -> list[dict[str, Any]]:
    """The inputs as form fields."""
    schema = agent.inputs.model_json_schema()
    shown = []
    for name, field in schema["properties"].items() if "properties" in schema else ():
        kind = schema.get("$defs", {}).get(field.get("$ref", "").rpartition("/")[2], field)
        shown.append(
            {
                "name": name,
                "label": field.get("title") or name.replace("_", " ").capitalize(),
                "pick": field.get("pick"),
                "options": kind.get("enum"),
                "default": field.get("default"),
            }
        )
    return shown


@router.get("/registry")
async def list_agents(caller: Caller):
    """Every agent, with its tools and limits, and whether the caller may run it."""
    from apps.agent_service.providers.manager import LLMProviderManager

    llm_status = LLMProviderManager().describe_active()
    return {
        "model_ready": bool(llm_status["has_external_llm"] or get_settings().openai_api_key),
        "active_llm": llm_status,
        "items": [
            {
                "key": a.key,
                "title": a.title,
                "group": a.group,
                "what": a.what,
                "inputs": _fields(a),
                "tools": [
                    {"name": t.name, "what": t.what, "writes": t.writes}
                    for t in (TOOLS[name] for name in a.tools)
                ],
                "uses_model": a.writes_prose and a.key != "grant-application",
                "skills": a.skills,
                "seconds": a.seconds,
                "retries": a.retries,
                "can_run": may_use(caller, a),
            }
            for a in AGENTS.values()
        ],
    }


@router.get("/choices/{kind}")
async def list_choices(kind: str, session: Session, caller: Caller):
    """The records an agent can be pointed at."""
    async with refusals():
        return {"items": await choices(session, caller, kind)}


@router.post("/registry/{key}/run", status_code=201)
async def run_one(key: str, payload: RunIn, request: Request, session: Session, caller: Caller):
    """Run an agent now. It acts with the caller's permissions and sends nothing."""
    async with refusals():
        run, _ = await run_agent(
            request.app.state.session_maker,
            get_settings(),
            caller,
            key,
            payload.inputs,
            model=get_default_model(),
            sender=await sender_name(session, caller),
        )
    return _out(run)


def _out(run: AgentRun) -> dict[str, Any]:
    agent = AGENTS.get(run.agent_name)
    return out(run, title=agent.title if agent else run.agent_name)


@router.get("/history")
async def list_history(
    session: Session,
    caller: Caller,
    agent: str | None = None,
    to_review: bool = False,
    limit: Limit = 50,
    offset: Offset = 0,
):
    """Runs the caller may read, newest first."""
    seen = [a for a in ("fundraising", "sales", "marketing") if caller.can(f"{a}.read")]
    query = select(AgentRun).where(
        or_(AgentRun.area.in_(seen), and_(AgentRun.area == "agents", AgentRun.actor == caller.name))
    )
    if agent:
        query = query.where(AgentRun.agent_name == agent)
    if to_review:
        query = query.where(AgentRun.needs_review.is_(True))
    total, rows = await page(session, query, [AgentRun.id.desc()], limit, offset)
    return {"total": total, "items": [_out(r) for r in rows]}


async def _run(session, caller, run_id: int) -> AgentRun:
    run = await find(session, AgentRun, run_id)
    if not may_read(caller, run):
        raise HTTPException(status_code=404, detail=f"No agent run {run_id}")
    return run


@router.get("/history/{run_id}")
async def get_history(run_id: int, session: Session, caller: Caller):
    return _out(await _run(session, caller, run_id))


@router.post("/history/{run_id}/review")
async def review_run(run_id: int, payload: ReviewIn, session: Session, caller: Caller):
    """Say whether what an agent wrote may be used. Sends nothing."""
    run = await _run(session, caller, run_id)
    async with refusals():
        await review(session, caller, run, payload.approve, payload.note)
        await session.commit()
        await session.refresh(run)
    return _out(run)
