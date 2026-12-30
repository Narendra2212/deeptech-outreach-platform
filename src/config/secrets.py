"""Encrypted credential storage, configurable from the UI.

Why this exists
---------------
Credentials previously came from environment variables only, which meant
configuring Gmail or OpenAI required shell access to a deployed host. Operators
need to set them from the interface instead.

Storing secrets in a database that an application can read is only acceptable
with envelope encryption, so that is what this does:

* **One** key stays in the environment: ``SECRET_ENCRYPTION_KEY``.
* Every other credential is encrypted with it and stored in ``app_secrets``.
* The plaintext is **never returned** by any read path. :meth:`SecretStore.get`
  exists for the application; :meth:`SecretStore.describe` is what the API and
  UI use, and it returns only a masked hint.

What this is not
----------------
This is not a replacement for AWS Secrets Manager. The master key still lives in
the environment, and anyone with both the database and that key has everything.
It removes shell access from the configuration loop and keeps credentials out of
logs and API responses; it does not provide rotation, per-secret access control,
or an independent audit of who read a secret. ``docs/DEPLOYMENT_READINESS.md``
still lists a managed secrets service as a production blocker.
"""

from __future__ import annotations

import base64
import hashlib
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "MANAGED_SECRETS",
    "SecretDescriptor",
    "SecretEncryptionError",
    "SecretStore",
    "UnknownSecretError",
    "apply_stored_credentials",
    "generate_master_key",
    "load_stored_credentials_sync",
]


class SecretEncryptionError(RuntimeError):
    """Raised when the master key is missing or a value cannot be decrypted."""


class UnknownSecretError(KeyError):
    """Raised for a secret name the platform does not manage.

    Deliberately strict: an allow-list prevents the settings endpoint becoming a
    way to write arbitrary rows.
    """


@dataclass(frozen=True)
class SecretDescriptor:
    """Metadata for one managed credential."""

    name: str
    label: str
    group: str
    help_text: str
    #: Whether the platform refuses the related feature without it.
    required_for: str
    #: Shown in the UI as a placeholder; never a real value.
    placeholder: str = ""
    multiline: bool = False


#: The credentials the UI may configure. Anything absent here is rejected.
MANAGED_SECRETS: tuple[SecretDescriptor, ...] = (
    SecretDescriptor(
        name="GEMINI_API_KEY",
        label="Gemini API key (free tier supported)",
        group="Language model",
        help_text=(
            "Free or paid Google AI Studio API key (aistudio.google.com/apikey). "
            "Powers AI email personalization, rewrites, and outreach agents using "
            "gemini-helium by default. Preferred automatically when set."
        ),
        required_for="Agent runs & AI email outreach",
        placeholder="AIza...",
    ),
    SecretDescriptor(
        name="GROQ_API_KEY",
        label="Groq Cloud API key (free tier supported)",
        group="Language model",
        help_text="Fast free-tier LLM API (console.groq.com, default llama-3.3-70b-versatile).",
        required_for="Agent runs & AI email outreach",
        placeholder="gsk_...",
    ),
    SecretDescriptor(
        name="XAI_API_KEY",
        label="xAI Grok API key",
        group="Language model",
        help_text="xAI Grok API key (console.x.ai, default grok-3-mini).",
        required_for="Agent runs & AI email outreach",
        placeholder="xai-...",
    ),
    SecretDescriptor(
        name="OPENAI_API_KEY",
        label="OpenAI API key",
        group="Language model",
        help_text=(
            "Optional alternative or fallback LLM provider for agents and drafting. "
            "Configure either a free Gemini API key or an OpenAI API key."
        ),
        required_for="Agent runs",
        placeholder="sk-...",
    ),
    SecretDescriptor(
        name="SMTP_HOST",
        label="SMTP host (GoDaddy / custom domain)",
        group="Outreach email",
        help_text=(
            "Use smtpout.secureserver.net for GoDaddy Workspace Email, or "
            "smtp.office365.com for GoDaddy Microsoft 365. Works without Gmail OAuth."
        ),
        required_for="Sending outreach via SMTP",
        placeholder="smtpout.secureserver.net",
    ),
    SecretDescriptor(
        name="SMTP_PORT",
        label="SMTP port",
        group="Outreach email",
        help_text="465 (SSL, default for GoDaddy Workspace) or 587 (STARTTLS, M365).",
        required_for="Sending outreach via SMTP",
        placeholder="465",
    ),
    SecretDescriptor(
        name="SMTP_USER",
        label="SMTP username",
        group="Outreach email",
        help_text="Full mailbox address used to sign in to SMTP.",
        required_for="Sending outreach via SMTP",
        placeholder="narendra@aeroradynamics.in",
    ),
    SecretDescriptor(
        name="SMTP_PASSWORD",
        label="SMTP password / app password",
        group="Outreach email",
        help_text="Mailbox password (or app password if MFA is enabled on Microsoft 365).",
        required_for="Sending outreach via SMTP",
    ),
    SecretDescriptor(
        name="SMTP_FROM",
        label="SMTP sending address",
        group="Outreach email",
        help_text="The From address on outgoing campaign and notification emails.",
        required_for="Sending outreach via SMTP",
        placeholder="narendra@aeroradynamics.in",
    ),
    SecretDescriptor(
        name="IMAP_HOST",
        label="IMAP host (GoDaddy reply sync, optional)",
        group="Outreach email",
        help_text=(
            "Enables automatic reply, bounce & unsubscribe tracking for SMTP mailboxes. "
            "Use imap.secureserver.net (GoDaddy Workspace) or outlook.office365.com (M365)."
        ),
        required_for="Automatic reply sync via IMAP",
        placeholder="imap.secureserver.net",
    ),
    SecretDescriptor(
        name="IMAP_PORT",
        label="IMAP port (optional, default 993)",
        group="Outreach email",
        help_text="SSL IMAP port (993 for GoDaddy Workspace and Microsoft 365).",
        required_for="Automatic reply sync via IMAP",
        placeholder="993",
    ),
    SecretDescriptor(
        name="GMAIL_CLIENT_ID",
        label="Gmail OAuth client ID (optional)",
        group="Outreach email",
        help_text="Only for Google Workspace / Gmail accounts. From Google Cloud console, OAuth 2.0 Client IDs.",
        required_for="Sending outreach via Gmail",
        placeholder="....apps.googleusercontent.com",
    ),
    SecretDescriptor(
        name="GMAIL_CLIENT_SECRET",
        label="Gmail OAuth client secret (optional)",
        group="Outreach email",
        help_text="Issued alongside the Gmail client ID.",
        required_for="Sending outreach via Gmail",
    ),
    SecretDescriptor(
        name="GMAIL_REFRESH_TOKEN",
        label="Gmail refresh token (optional)",
        group="Outreach email",
        help_text=(
            "Obtained once through the Google consent flow. The gmail.send scope is enough to "
            "send. Add gmail.compose to leave drafts in Gmail, and gmail.readonly to bring "
            "replies in by themselves; that lets this service read the mailbox. Add "
            "calendar.events and calendar.freebusy to put meetings in Google Calendar when asked."
        ),
        required_for="Sending outreach via Gmail",
    ),
    SecretDescriptor(
        name="GMAIL_SENDER_ADDRESS",
        label="Gmail sending address (optional)",
        group="Outreach email",
        help_text="The From address on Gmail OAuth emails.",
        required_for="Sending outreach via Gmail",
        placeholder="founder@aerora.example",
    ),
    SecretDescriptor(
        name="TAVILY_API_KEY",
        label="Tavily Search API key (free: 1,000 searches/mo)",
        group="Search providers",
        help_text="Free forever tier at tavily.com (no credit card). Primary search engine for VC, investor, and lead discovery.",
        required_for="Discovery",
        placeholder="tvly-...",
    ),
    SecretDescriptor(
        name="SERPAPI_KEY",
        label="SerpAPI key (free tier supported)",
        group="Search providers",
        help_text="Free tier at serpapi.com. Fallback Google SERP JSON API when Tavily is unset or rate-limited.",
        required_for="Discovery",
    ),
    SecretDescriptor(
        name="ERP_BASE_URL",
        label="ERPNext address",
        group="ERPNext",
        help_text="Where the ERPNext service answers. scripts/setup_erpnext.py prepares it.",
        required_for="Finance, purchasing, stock and production",
        placeholder="https://erp.example.com",
    ),
    SecretDescriptor(
        name="ERP_API_KEY",
        label="ERPNext API key",
        group="ERPNext",
        help_text="Printed by scripts/setup_erpnext.py.",
        required_for="Finance, purchasing, stock and production",
    ),
    SecretDescriptor(
        name="ERP_API_SECRET",
        label="ERPNext API secret",
        group="ERPNext",
        help_text="Printed by scripts/setup_erpnext.py. Running it again replaces this.",
        required_for="Finance, purchasing, stock and production",
    ),
    SecretDescriptor(
        name="RAZORPAYX_KEY_ID",
        label="RazorpayX key ID",
        group="Bank feed",
        help_text="From the RazorpayX dashboard, under Developer Controls. The platform only "
        "reads transactions with it. Never enter a banking password here.",
        required_for="Automatic bank feed",
        placeholder="rzp_live_...",
    ),
    SecretDescriptor(
        name="RAZORPAYX_KEY_SECRET",
        label="RazorpayX key secret",
        group="Bank feed",
        help_text="Shown once when the key is created.",
        required_for="Automatic bank feed",
    ),
    SecretDescriptor(
        name="RAZORPAYX_ACCOUNT_NUMBER",
        label="RazorpayX account number",
        group="Bank feed",
        help_text="The account whose transactions are read. Stored encrypted.",
        required_for="Automatic bank feed",
    ),
)

_BY_NAME: Mapping[str, SecretDescriptor] = {s.name: s for s in MANAGED_SECRETS}


def generate_master_key() -> str:
    """Generate a master key suitable for ``SECRET_ENCRYPTION_KEY``."""
    from cryptography.fernet import Fernet

    return Fernet.generate_key().decode("ascii")


def _derive_fernet(raw_key: str):
    """Build a Fernet from the configured master key.

    Accepts either a proper 32-byte urlsafe-base64 Fernet key or an arbitrary
    passphrase, which is hashed to the right length. The passphrase path exists
    because operators will paste one in; it is weaker than a generated key and
    the UI says so.
    """
    from cryptography.fernet import Fernet

    candidate = raw_key.strip()
    try:
        return Fernet(candidate.encode("ascii"))
    except Exception:
        digest = hashlib.sha256(candidate.encode("utf-8")).digest()
        return Fernet(base64.urlsafe_b64encode(digest))


def can_seal() -> bool:
    return bool(os.environ.get("SECRET_ENCRYPTION_KEY"))


def seal(value: str) -> str:
    """Encrypt something that is kept outside the credential store."""
    return _derive_fernet(os.environ["SECRET_ENCRYPTION_KEY"]).encrypt(value.encode()).decode()


def unseal(value: str) -> str:
    return _derive_fernet(os.environ["SECRET_ENCRYPTION_KEY"]).decrypt(value.encode()).decode()


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def mask(value: str) -> str:
    """Render a credential for display.

    Shows only the last four characters, which is enough to confirm *which*
    key is configured without disclosing it. Short values are fully masked
    rather than partially revealed.
    """
    if not value:
        return ""
    if len(value) <= 8:
        return "•" * len(value)
    return f"{'•' * 8}{value[-4:]}"


class SecretStore:
    """Reads and writes encrypted credentials."""

    def __init__(self, session: AsyncSession, *, master_key: str | None = None):
        self.session = session
        self._raw_key = master_key or os.environ.get("SECRET_ENCRYPTION_KEY", "")

    @property
    def is_configured(self) -> bool:
        """Whether a master key is available.

        Checked before any read or write so a missing key surfaces as a clear
        error rather than a decryption failure.
        """
        return bool(self._raw_key)

    def _fernet(self):
        if not self._raw_key:
            raise SecretEncryptionError(
                "SECRET_ENCRYPTION_KEY is not set. Generate one with "
                '`python -c "from src.config.secrets import generate_master_key; '
                'print(generate_master_key())"` and set it in the environment '
                "before configuring credentials."
            )
        return _derive_fernet(self._raw_key)

    @staticmethod
    def descriptor(name: str) -> SecretDescriptor:
        if name not in _BY_NAME:
            raise UnknownSecretError(
                f"{name!r} is not a managed credential. Managed names: "
                f"{', '.join(sorted(_BY_NAME))}"
            )
        return _BY_NAME[name]

    async def set(self, name: str, value: str, *, actor: str) -> None:
        """Store or replace a credential.

        Args:
            name: Must be in :data:`MANAGED_SECRETS`.
            value: The plaintext. Never logged.
            actor: Who set it, recorded for audit.

        Raises:
            UnknownSecretError: Name not managed.
            ValueError: Empty value. Clearing is :meth:`delete`, so an
                accidental blank submission cannot silently unset a credential.
        """
        self.descriptor(name)

        if not value or not value.strip():
            raise ValueError(f"{name} cannot be set to an empty value. Use delete to clear it.")

        from src.database.models import AppSecret

        token = self._fernet().encrypt(value.strip().encode("utf-8")).decode("ascii")
        hint = mask(value.strip())

        existing = await self.session.execute(select(AppSecret).where(AppSecret.name == name))
        secret = existing.scalar_one_or_none()

        if secret is None:
            secret = AppSecret(name=name)
            self.session.add(secret)

        secret.ciphertext = token
        secret.hint = hint
        secret.updated_by = actor
        secret.updated_at = _utcnow()
        await self.session.flush()

        # The value itself never reaches the log.
        logger.info("Credential updated", name=name, actor=actor, hint=hint)

    async def get(self, name: str) -> str | None:
        """Return the plaintext, for application use only.

        Never call this from a request handler that serialises its result. Use
        :meth:`describe` for anything the UI or API returns.
        """
        self.descriptor(name)

        from src.database.models import AppSecret

        result = await self.session.execute(select(AppSecret).where(AppSecret.name == name))
        secret = result.scalar_one_or_none()
        if secret is None or not secret.ciphertext:
            return None

        try:
            return self._fernet().decrypt(secret.ciphertext.encode("ascii")).decode("utf-8")
        except Exception as exc:
            # Almost always a changed master key. Say so, because the stored
            # value is unrecoverable and must be re-entered.
            raise SecretEncryptionError(
                f"Could not decrypt {name}. The master key may have changed "
                f"since it was stored; the credential must be set again."
            ) from exc

    async def describe(self, name: str) -> dict[str, Any]:
        """Describe a credential without disclosing it."""
        descriptor = self.descriptor(name)

        from src.database.models import AppSecret

        result = await self.session.execute(select(AppSecret).where(AppSecret.name == name))
        secret = result.scalar_one_or_none()

        return {
            "name": descriptor.name,
            "label": descriptor.label,
            "group": descriptor.group,
            "help_text": descriptor.help_text,
            "required_for": descriptor.required_for,
            "placeholder": descriptor.placeholder,
            "is_set": secret is not None and bool(secret.ciphertext),
            "hint": secret.hint if secret else None,
            "updated_by": secret.updated_by if secret else None,
            "updated_at": (secret.updated_at.isoformat() if secret and secret.updated_at else None),
        }

    async def describe_all(self) -> list[dict[str, Any]]:
        """Describe every managed credential, grouped for display."""
        return [await self.describe(s.name) for s in MANAGED_SECRETS]

    async def delete(self, name: str, *, actor: str) -> bool:
        """Remove a credential. Returns whether one was present."""
        self.descriptor(name)

        from src.database.models import AppSecret

        result = await self.session.execute(select(AppSecret).where(AppSecret.name == name))
        secret = result.scalar_one_or_none()
        if secret is None:
            return False

        await self.session.delete(secret)
        await self.session.flush()
        logger.info("Credential deleted", name=name, actor=actor)
        return True

    async def as_environment(self) -> dict[str, str]:
        """Return every stored credential as an env-style mapping.

        Used at startup to populate settings from the database so the rest of
        the application keeps reading configuration the way it already does.
        A credential that fails to decrypt is skipped with a warning rather
        than aborting startup, so one bad row cannot take the platform down.
        """
        out: dict[str, str] = {}
        for descriptor in MANAGED_SECRETS:
            try:
                value = await self.get(descriptor.name)
            except SecretEncryptionError as exc:
                logger.warning(
                    "Skipping undecryptable credential",
                    name=descriptor.name,
                    error=str(exc),
                )
                continue
            if value:
                out[descriptor.name] = value
        return out


# ---------------------------------------------------------------------------
# Making stored credentials take effect
# ---------------------------------------------------------------------------

#: Names this process has injected, mapped to whatever the environment held
#: beforehand. Clearing a credential in the UI restores the deployment's own
#: environment value rather than blanking it.
_INJECTED: dict[str, str | None] = {}


def _alias_to_field() -> dict[str, str]:
    """Map each ``Settings`` env alias to its attribute name."""
    from src.config.settings import Settings

    return {(field.alias or name.upper()): name for name, field in Settings.model_fields.items()}


async def apply_stored_credentials(session: AsyncSession) -> list[str]:
    """Make UI-configured credentials visible to the running application.

    Every consumer in the platform reads credentials through
    :func:`src.config.settings.get_settings`, which is populated from the
    environment and cached for the process lifetime. Two modules bind that
    cached object at import time, so clearing the cache would not reach them.
    Instead this writes the stored values into ``os.environ`` *and* updates the
    live ``Settings`` object in place, which is the same instance every
    consumer holds. A credential saved in the interface therefore takes effect
    on the next call without a restart.

    Precedence: a credential in the database wins over an environment variable
    of the same name, because it is what an operator set most recently.
    Deleting it in the UI restores the environment value.

    Returns:
        The names now in effect from the database, sorted.

    Note:
        Injecting into ``os.environ`` exposes these values to child processes,
        which is the same exposure as configuring them as environment variables
        in the first place. That is no worse than the baseline, but it is a
        reason this does not replace a managed secrets service.
    """
    from src.config.settings import get_settings

    store = SecretStore(session)
    if not store.is_configured:
        return []

    stored = await store.as_environment()
    alias_map = _alias_to_field()
    live = get_settings()
    applied: list[str] = []

    for descriptor in MANAGED_SECRETS:
        name = descriptor.name
        value = stored.get(name)

        if value:
            if name not in _INJECTED:
                _INJECTED[name] = os.environ.get(name)
            os.environ[name] = value
            applied.append(name)
        elif name in _INJECTED:
            previous = _INJECTED.pop(name)
            if previous is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = previous

        field = alias_map.get(name)
        if field is not None:
            setattr(live, field, os.environ.get(name) or None)

    # Names only; not logging the values is the whole point.
    logger.info("Applied stored credentials", names=sorted(applied))
    return sorted(applied)


def load_stored_credentials_sync() -> list[str]:
    """Apply stored credentials from a synchronous context.

    For the Celery worker, which starts outside any event loop and would
    otherwise never see a credential entered in the interface -- it is the
    process that dispatches outreach and runs discovery, so that gap would mean
    Gmail keys saved in Settings silently had no effect on sending.

    Builds and disposes its own engine rather than using the shared one. The
    shared pool's connections are bound to whichever loop created them, and
    ``asyncio.run`` closes its loop on return, which would leave pooled asyncpg
    connections unusable for the tasks that follow.

    Returns:
        The names now in effect, or an empty list if anything went wrong. This
        never raises: a worker that cannot read the credential table should
        start and fail loudly on the task that needs one, not refuse to boot.
    """
    import asyncio

    async def _load() -> list[str]:
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        from src.database.connection import DATABASE_URL

        engine = create_async_engine(DATABASE_URL, pool_pre_ping=True)
        try:
            maker = async_sessionmaker(engine, expire_on_commit=False)
            async with maker() as session:
                return await apply_stored_credentials(session)
        finally:
            await engine.dispose()

    try:
        return asyncio.run(_load())
    except Exception as exc:  # noqa: BLE001 - startup must not be blocked
        logger.warning("Could not load stored credentials", error=str(exc))
        return []
