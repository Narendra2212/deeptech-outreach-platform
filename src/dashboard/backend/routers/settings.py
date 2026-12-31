"""Settings API: configure credentials from the interface.

Write-only by design
--------------------
No endpoint here returns a stored credential. ``GET`` returns a masked hint and
whether a value is present; ``PUT`` accepts a new value; ``DELETE`` clears one.
There is deliberately no way to read a secret back, so a compromised session
cannot exfiltrate what it did not already know.

Values are also excluded from request logging: the payload model is never echoed
in a response and the service layer logs only the masked hint.

Access control
--------------
Reading needs ``settings.read`` and changing needs ``settings.write``. The shared
API key still has both until ``ALLOW_SHARED_API_KEY`` is false.
"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.secrets import (
    MANAGED_SECRETS,
    SecretEncryptionError,
    SecretStore,
    UnknownSecretError,
    apply_stored_credentials,
)
from src.core.identity import recorded_actor
from src.database.connection import get_db

router = APIRouter(prefix="/api/settings", tags=["settings"])


async def get_session() -> AsyncSession:
    async for session in get_db():
        yield session


class SecretIn(BaseModel):
    """A credential being set.

    ``value`` is write-only: it appears in no response model anywhere.
    """

    value: str = Field(min_length=1, max_length=4000)
    actor: str = Field(min_length=1, max_length=200)


@router.get("/credentials")
async def list_credentials(session: AsyncSession = Depends(get_session)):
    """List managed credentials with their status.

    Returns a masked hint, never a value. ``encryption_configured`` tells the
    UI whether the master key is present, since nothing can be stored without
    it.
    """
    store = SecretStore(session)

    if not store.is_configured:
        return {
            "encryption_configured": False,
            "message": (
                "SECRET_ENCRYPTION_KEY is not set. Credentials cannot be stored "
                "until it is present in the environment."
            ),
            "items": [
                {
                    "name": s.name,
                    "label": s.label,
                    "group": s.group,
                    "help_text": s.help_text,
                    "required_for": s.required_for,
                    "placeholder": s.placeholder,
                    "is_set": False,
                    "hint": None,
                }
                for s in MANAGED_SECRETS
            ],
        }

    items = await store.describe_all()
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        groups.setdefault(item["group"], []).append(item)

    return {
        "encryption_configured": True,
        "items": items,
        "groups": [{"name": name, "items": entries} for name, entries in groups.items()],
        "configured_count": sum(1 for i in items if i["is_set"]),
        "total": len(items),
    }


@router.put("/credentials/{name}")
async def set_credential(
    request: Request,
    payload: SecretIn,
    name: str = Path(min_length=1, max_length=100),
    session: AsyncSession = Depends(get_session),
):
    """Store or replace a credential.

    Returns the masked descriptor, not the value.
    """
    store = SecretStore(session)

    try:
        await store.set(name, payload.value, actor=recorded_actor(request, payload.actor))
    except UnknownSecretError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SecretEncryptionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    await session.commit()
    # Take effect now rather than on the next restart, so an operator who has
    # just pasted a key can use the feature it unlocks.
    await apply_stored_credentials(session)
    container = getattr(request.app.state, "platform_container", None)
    if container is not None:
        from src.platform.clients.agent_client import sync_agent_credentials_from_env

        await sync_agent_credentials_from_env(container.agent_client)
    return await store.describe(name)


@router.delete("/credentials/{name}")
async def delete_credential(
    request: Request,
    name: str = Path(min_length=1, max_length=100),
    actor: str = "unknown",
    session: AsyncSession = Depends(get_session),
):
    """Clear a credential."""
    store = SecretStore(session)

    try:
        removed = await store.delete(name, actor=recorded_actor(request, actor))
    except UnknownSecretError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if not removed:
        raise HTTPException(status_code=404, detail=f"{name} is not set")

    await session.commit()
    # Withdraw it from the running configuration too, otherwise the feature
    # would keep working until the next restart.
    await apply_stored_credentials(session)
    container = getattr(request.app.state, "platform_container", None)
    if container is not None:
        from src.platform.clients.agent_client import sync_agent_credentials_from_env

        await sync_agent_credentials_from_env(container.agent_client)
    return await store.describe(name)


@router.get("/readiness")
async def feature_readiness(session: AsyncSession = Depends(get_session)):
    """Report which features are usable with the credentials now configured.

    The UI uses this to disable actions that would fail, rather than letting an
    operator trigger something that returns 503.
    """
    store = SecretStore(session)

    if not store.is_configured:
        configured: set[str] = set()
    else:
        configured = {item["name"] for item in await store.describe_all() if item["is_set"]}

    def ready(*names: str) -> bool:
        return all(n in configured for n in names)

    smtp_keys = ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM")
    gmail_keys = (
        "GMAIL_CLIENT_ID",
        "GMAIL_CLIENT_SECRET",
        "GMAIL_REFRESH_TOKEN",
        "GMAIL_SENDER_ADDRESS",
    )
    smtp = ready(*smtp_keys)
    gmail = ready(*gmail_keys)
    mail_ready = smtp or gmail
    # If an operator has started configuring Gmail (and not SMTP), report the
    # remaining Gmail fields rather than switching them to SMTP mid-setup.
    any_gmail = any(k in configured for k in gmail_keys)
    any_smtp = any(k in configured for k in smtp_keys)
    missing_mail = (
        []
        if mail_ready
        else [
            n
            for n in (gmail_keys if (any_gmail and not any_smtp) else smtp_keys)
            if n not in configured
        ]
    )

    from packages.contracts.providers import (
        describe_active_llm_from_env,
        list_llm_providers_from_env,
        visible_llm_secret_groups,
    )

    llm_secret_groups = visible_llm_secret_groups()
    llm_ready = any(ready(*secret_names) for secret_names in llm_secret_groups)
    active_llm = describe_active_llm_from_env()

    return {
        "encryption_configured": store.is_configured,
        "active_llm": active_llm,
        "llm_providers": list_llm_providers_from_env(),
        "features": [
            {
                "key": "agents",
                "label": "Agent drafting & AI outreach",
                "ready": llm_ready,
                "missing": [] if llm_ready else ["OPENAI_API_KEY"],
                "note": (
                    f"Active: {active_llm['provider']} ({active_llm['model']})"
                    if llm_ready
                    else "Add a free GEMINI_API_KEY (Google AI Studio) or an OPENAI_API_KEY."
                ),
            },
            {
                "key": "outreach_send",
                "label": "Sending outreach",
                "ready": mail_ready,
                "missing": missing_mail,
                "note": (
                    "Active via SMTP (GoDaddy / custom domain)."
                    if smtp
                    else "Active via Gmail OAuth."
                    if gmail
                    else "Configure SMTP (GoDaddy/custom domain) or Gmail OAuth. Drafting works without these."
                ),
            },
            {
                "key": "discovery",
                "label": "Investor and grant discovery",
                "ready": ready("TAVILY_API_KEY") or ready("SERPAPI_KEY"),
                "missing": [],
                "note": "Add a free TAVILY_API_KEY (1,000/mo free) or SERPAPI_KEY.",
            },
        ],
    }
