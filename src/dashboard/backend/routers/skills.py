"""Read-only API over the agent skill registry.

Exposes the imported skill packs so agents and operators can discover which
skills exist, what each needs as input, what it produces, and how they chain.

These endpoints do not execute skills. Selecting and running a skill is an agent
concern; this router only serves the catalogue.
"""

from fastapi import APIRouter, HTTPException, Query

from src.ai_engine.skills import SkillNotFoundError, get_registry

router = APIRouter(prefix="/api/skills", tags=["skills"])


@router.get("")
async def list_skills(
    pack: str | None = Query(None, description="Filter to one pack: fundraising or cfo"),
    q: str | None = Query(None, description="Substring match on name, description, tags"),
    include_restricted: bool = Query(
        False,
        description=(
            "Include skills withheld from default agent selection. These are "
            "reference-only and must not be executed."
        ),
    ),
):
    """List available skills.

    Restricted skills are excluded unless explicitly requested, so the default
    response is exactly the set an agent may act on.
    """
    if q and include_restricted:
        raise HTTPException(
            status_code=400,
            detail=(
                "include_restricted cannot be combined with q; "
                "search covers active skills only"
            ),
        )

    registry = get_registry()

    try:
        if q:
            skills = registry.search(q, pack=pack)
        elif include_restricted:
            skills = registry.all_skills(pack)
        else:
            skills = registry.active_skills(pack)
    except SkillNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return {
        "items": [
            {
                "name": s.name,
                "pack": s.pack,
                "category": s.category,
                "description": s.description,
                "version": s.version,
                "tags": list(s.tags),
                "inputs_required": list(s.inputs_required),
                "deliverables": list(s.deliverables),
                "related_skills": list(s.related_skills),
                "restricted": s.restricted,
                "restriction_reason": s.restriction_reason,
            }
            for s in skills
        ],
        "total": len(skills),
    }


@router.get("/graph")
async def skill_graph():
    """Return the skill dependency graph.

    Only edges whose target resolves within the registry are included, so the
    graph is safe to traverse.
    """
    graph = get_registry().dependency_graph()
    return {
        "nodes": list(graph),
        "edges": [
            {"from": name, "to": target}
            for name, targets in graph.items()
            for target in targets
        ],
    }


@router.get("/{name}")
async def get_skill(name: str):
    """Return one skill, including the instruction text handed to an agent.

    For restricted skills the body carries a leading notice marking it
    reference-only; that notice is part of the returned instructions by design.
    """
    try:
        skill = get_registry().get(name)
    except SkillNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"No skill named {name!r}") from exc

    return {
        "name": skill.name,
        "pack": skill.pack,
        "category": skill.category,
        "description": skill.description,
        "version": skill.version,
        "author": skill.author,
        "licence": skill.licence,
        "tags": list(skill.tags),
        "inputs_required": list(skill.inputs_required),
        "deliverables": list(skill.deliverables),
        "related_skills": list(skill.related_skills),
        "restricted": skill.restricted,
        "restriction_reason": skill.restriction_reason,
        "instructions": skill.instructions(),
    }
