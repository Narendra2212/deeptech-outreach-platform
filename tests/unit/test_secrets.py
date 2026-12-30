"""Tests for encrypted credential storage and the settings API.

The property worth protecting here is that a stored credential never comes back
out through a read path. Most of these tests assert absence rather than
presence: the plaintext must not appear in any descriptor, any API response
body, or any log record.

Runs against a real SQLite file with real Fernet encryption. Nothing is mocked,
because a mocked cipher would let an encoding bug through.
"""

import asyncio
import json
import os

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.config.secrets import (
    MANAGED_SECRETS,
    SecretEncryptionError,
    SecretStore,
    UnknownSecretError,
    apply_stored_credentials,
    generate_master_key,
    mask,
)
from src.config.settings import get_settings
from src.database.connection import Base

SECRET_TABLES = [Base.metadata.tables["app_secrets"]]

#: A value long enough that masking leaves a visible tail.
PLAINTEXT = "sk-live-0123456789abcdefXYZ9"


@pytest.fixture
def db_url(tmp_path):
    """A throwaway SQLite file containing only ``app_secrets``.

    A file rather than ``:memory:`` so every connection and event loop in a
    test sees the same database.
    """
    path = tmp_path / "secrets-test.sqlite"
    url = f"sqlite+aiosqlite:///{path.as_posix()}"

    async def _create():
        engine = create_async_engine(url)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all, tables=SECRET_TABLES)
        await engine.dispose()

    asyncio.run(_create())
    return url


def run_with_store(url, coro_factory, *, master_key):
    """Run one coroutine against a fresh session and commit it."""

    async def _run():
        engine = create_async_engine(url)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            store = SecretStore(session, master_key=master_key)
            result = await coro_factory(store, session)
            await session.commit()
        await engine.dispose()
        return result

    return asyncio.run(_run())


@pytest.fixture
def isolate_runtime_config():
    """Undo any mutation of the process environment or cached settings.

    ``apply_stored_credentials`` deliberately writes into ``os.environ`` and
    into the cached ``Settings`` singleton. Both are global, so a test that
    exercises it has to put them back or it will change the behaviour of every
    test that runs afterwards.
    """
    from src.config import secrets as secrets_module

    names = [d.name for d in MANAGED_SECRETS] + ["SECRET_ENCRYPTION_KEY"]
    saved_env = {name: os.environ.get(name) for name in names}
    live = get_settings()
    fields = [field for alias, field in secrets_module._alias_to_field().items() if alias in names]
    saved_fields = {field: getattr(live, field, None) for field in fields}
    saved_injected = dict(secrets_module._INJECTED)

    yield

    for name, value in saved_env.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    for field, value in saved_fields.items():
        setattr(live, field, value)
    secrets_module._INJECTED.clear()
    secrets_module._INJECTED.update(saved_injected)


# -- masking ---------------------------------------------------------------


def test_mask_shows_only_the_last_four_characters():
    masked = mask(PLAINTEXT)

    assert masked.endswith("XYZ9")
    assert PLAINTEXT[:-4] not in masked
    assert masked.count("\u2022") == 8


@pytest.mark.parametrize("value", ["a", "abcd", "12345678"])
def test_mask_hides_short_values_entirely(value):
    """A short key would be mostly disclosed by showing four characters."""
    masked = mask(value)

    assert set(masked) == {"\u2022"}
    assert len(masked) == len(value)


def test_mask_of_empty_value_is_empty():
    assert mask("") == ""


# -- storage round trip ----------------------------------------------------


def test_stored_credential_round_trips(db_url):
    key = generate_master_key()

    async def _set(store, _session):
        await store.set("OPENAI_API_KEY", PLAINTEXT, actor="tester")

    run_with_store(db_url, _set, master_key=key)

    async def _get(store, _session):
        return await store.get("OPENAI_API_KEY")

    assert run_with_store(db_url, _get, master_key=key) == PLAINTEXT


def test_ciphertext_in_the_database_is_not_the_plaintext(db_url):
    """A database dump on its own must not disclose the credential."""
    key = generate_master_key()

    async def _set(store, _session):
        await store.set("OPENAI_API_KEY", PLAINTEXT, actor="tester")

    run_with_store(db_url, _set, master_key=key)

    async def _read_raw():
        from sqlalchemy import select

        from src.database.models import AppSecret

        engine = create_async_engine(db_url)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            result = await session.execute(select(AppSecret))
            rows = [(r.name, r.ciphertext, r.hint) for r in result.scalars().all()]
        await engine.dispose()
        return rows

    rows = asyncio.run(_read_raw())

    assert len(rows) == 1
    name, ciphertext, hint = rows[0]
    assert name == "OPENAI_API_KEY"
    assert PLAINTEXT not in ciphertext
    assert PLAINTEXT not in hint
    assert hint.endswith("XYZ9")


def test_set_replaces_rather_than_duplicating(db_url):
    key = generate_master_key()

    async def _set_twice(store, _session):
        await store.set("OPENAI_API_KEY", "first-value-aaaa", actor="one")
        await store.set("OPENAI_API_KEY", "second-value-bbbb", actor="two")
        return await store.describe("OPENAI_API_KEY")

    described = run_with_store(db_url, _set_twice, master_key=key)

    async def _get(store, _session):
        return await store.get("OPENAI_API_KEY")

    assert run_with_store(db_url, _get, master_key=key) == "second-value-bbbb"
    assert described["updated_by"] == "two"


def test_describe_never_contains_the_plaintext(db_url):
    key = generate_master_key()

    async def _set_and_describe(store, _session):
        await store.set("OPENAI_API_KEY", PLAINTEXT, actor="tester")
        return await store.describe("OPENAI_API_KEY")

    described = run_with_store(db_url, _set_and_describe, master_key=key)

    assert PLAINTEXT not in json.dumps(described)
    assert described["is_set"] is True
    assert described["hint"].endswith("XYZ9")


def test_describe_of_unset_credential_reports_not_set(db_url):
    async def _describe(store, _session):
        return await store.describe("GMAIL_CLIENT_ID")

    described = run_with_store(db_url, _describe, master_key=generate_master_key())

    assert described["is_set"] is False
    assert described["hint"] is None
    assert described["label"]  # metadata is still available for the form


def test_describe_all_covers_every_managed_secret(db_url):
    async def _describe_all(store, _session):
        return await store.describe_all()

    items = run_with_store(db_url, _describe_all, master_key=generate_master_key())

    assert [i["name"] for i in items] == [d.name for d in MANAGED_SECRETS]


# -- rejection -------------------------------------------------------------


def test_unknown_secret_name_is_rejected(db_url):
    """The allow-list stops the settings endpoint writing arbitrary rows."""

    async def _set(store, _session):
        await store.set("AWS_SECRET_ACCESS_KEY", "value", actor="tester")

    with pytest.raises(UnknownSecretError):
        run_with_store(db_url, _set, master_key=generate_master_key())


@pytest.mark.parametrize("value", ["", "   ", "\t\n"])
def test_blank_value_is_rejected_rather_than_clearing(db_url, value):
    """An accidental blank submission must not silently unset a credential."""
    key = generate_master_key()

    async def _set(store, _session):
        await store.set("OPENAI_API_KEY", PLAINTEXT, actor="tester")

    run_with_store(db_url, _set, master_key=key)

    async def _blank(store, _session):
        await store.set("OPENAI_API_KEY", value, actor="tester")

    with pytest.raises(ValueError):
        run_with_store(db_url, _blank, master_key=key)

    async def _get(store, _session):
        return await store.get("OPENAI_API_KEY")

    assert run_with_store(db_url, _get, master_key=key) == PLAINTEXT


def test_writing_without_a_master_key_fails_loudly(db_url):
    async def _set(store, _session):
        await store.set("OPENAI_API_KEY", PLAINTEXT, actor="tester")

    with pytest.raises(SecretEncryptionError) as excinfo:
        run_with_store(db_url, _set, master_key="")

    assert "SECRET_ENCRYPTION_KEY" in str(excinfo.value)


def test_store_without_master_key_reports_unconfigured(db_url):
    async def _check(store, _session):
        return store.is_configured

    assert run_with_store(db_url, _check, master_key="") is False
    assert run_with_store(db_url, _check, master_key=generate_master_key()) is True


# -- key handling ----------------------------------------------------------


def test_passphrase_master_key_is_accepted(db_url):
    """Operators paste passphrases; it has to work, even though it is weaker."""
    passphrase = "a plain English passphrase, not a Fernet key"

    async def _set(store, _session):
        await store.set("OPENAI_API_KEY", PLAINTEXT, actor="tester")

    run_with_store(db_url, _set, master_key=passphrase)

    async def _get(store, _session):
        return await store.get("OPENAI_API_KEY")

    assert run_with_store(db_url, _get, master_key=passphrase) == PLAINTEXT


def test_changed_master_key_reports_that_the_value_must_be_re_entered(db_url):
    """The failure has to name the remedy: the stored value is unrecoverable."""

    async def _set(store, _session):
        await store.set("OPENAI_API_KEY", PLAINTEXT, actor="tester")

    run_with_store(db_url, _set, master_key=generate_master_key())

    async def _get(store, _session):
        return await store.get("OPENAI_API_KEY")

    with pytest.raises(SecretEncryptionError) as excinfo:
        run_with_store(db_url, _get, master_key=generate_master_key())

    message = str(excinfo.value)
    assert "master key" in message
    assert "set again" in message


def test_as_environment_skips_undecryptable_rows(db_url):
    """One unreadable credential must not take the whole platform down."""
    good_key = generate_master_key()

    async def _set_good(store, _session):
        await store.set("GMAIL_CLIENT_ID", "readable-client-id", actor="tester")

    run_with_store(db_url, _set_good, master_key=good_key)

    # Write a row encrypted under a different key, as a rotation would leave it.
    async def _set_stale(store, _session):
        await store.set("OPENAI_API_KEY", PLAINTEXT, actor="tester")

    run_with_store(db_url, _set_stale, master_key=generate_master_key())

    async def _env(store, _session):
        return await store.as_environment()

    env = run_with_store(db_url, _env, master_key=good_key)

    assert env == {"GMAIL_CLIENT_ID": "readable-client-id"}


def test_delete_reports_whether_anything_was_removed(db_url):
    key = generate_master_key()

    async def _delete_missing(store, _session):
        return await store.delete("OPENAI_API_KEY", actor="tester")

    assert run_with_store(db_url, _delete_missing, master_key=key) is False

    async def _set(store, _session):
        await store.set("OPENAI_API_KEY", PLAINTEXT, actor="tester")

    run_with_store(db_url, _set, master_key=key)

    async def _delete(store, _session):
        return await store.delete("OPENAI_API_KEY", actor="tester")

    assert run_with_store(db_url, _delete, master_key=key) is True

    async def _get(store, _session):
        return await store.get("OPENAI_API_KEY")

    assert run_with_store(db_url, _get, master_key=key) is None


def test_generated_master_key_is_usable_as_is():
    from cryptography.fernet import Fernet

    # Round-trips through Fernet without the passphrase fallback, which is the
    # point of generating one.
    Fernet(generate_master_key().encode("ascii"))


# -- taking effect in the running process -----------------------------------


def test_apply_stored_credentials_updates_live_settings(db_url, isolate_runtime_config):
    """A credential saved in the UI has to reach the modules that read it.

    Two modules bind the cached ``Settings`` object at import time, so the
    object itself must be updated, not just the environment.
    """
    key = generate_master_key()
    os.environ["SECRET_ENCRYPTION_KEY"] = key
    os.environ.pop("OPENAI_API_KEY", None)
    get_settings().openai_api_key = None

    async def _set(store, _session):
        await store.set("OPENAI_API_KEY", PLAINTEXT, actor="tester")

    run_with_store(db_url, _set, master_key=key)

    async def _apply():
        engine = create_async_engine(db_url)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            applied = await apply_stored_credentials(session)
        await engine.dispose()
        return applied

    applied = asyncio.run(_apply())

    assert applied == ["OPENAI_API_KEY"]
    assert os.environ["OPENAI_API_KEY"] == PLAINTEXT
    assert get_settings().openai_api_key == PLAINTEXT


def test_clearing_a_credential_restores_the_environment_value(db_url, isolate_runtime_config):
    """Deleting in the UI must not blank a value the deployment itself set."""
    key = generate_master_key()
    os.environ["SECRET_ENCRYPTION_KEY"] = key
    os.environ["OPENAI_API_KEY"] = "from-the-deployment-environment"

    async def _set(store, _session):
        await store.set("OPENAI_API_KEY", PLAINTEXT, actor="tester")

    run_with_store(db_url, _set, master_key=key)

    async def _apply():
        engine = create_async_engine(db_url)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            await apply_stored_credentials(session)
        await engine.dispose()

    asyncio.run(_apply())
    assert os.environ["OPENAI_API_KEY"] == PLAINTEXT

    async def _delete(store, _session):
        await store.delete("OPENAI_API_KEY", actor="tester")

    run_with_store(db_url, _delete, master_key=key)
    asyncio.run(_apply())

    assert os.environ["OPENAI_API_KEY"] == "from-the-deployment-environment"
    assert get_settings().openai_api_key == "from-the-deployment-environment"


def test_sync_loader_never_raises_when_the_database_is_unreachable(
    isolate_runtime_config,
):
    """The Celery worker calls this at process start.

    A worker that cannot reach the credential table should boot and fail on the
    task that needs a credential, not refuse to start at all -- otherwise one
    database hiccup takes down scheduled crawling, deduplication and ranking
    along with it.
    """
    from src.config.secrets import load_stored_credentials_sync

    os.environ["SECRET_ENCRYPTION_KEY"] = generate_master_key()

    # No PostgreSQL is running in unit tests, so the connection fails.
    assert load_stored_credentials_sync() == []


def test_apply_without_master_key_is_a_no_op(db_url, isolate_runtime_config):
    os.environ.pop("SECRET_ENCRYPTION_KEY", None)

    async def _apply():
        engine = create_async_engine(db_url)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            applied = await apply_stored_credentials(session)
        await engine.dispose()
        return applied

    assert asyncio.run(_apply()) == []


# -- settings API ----------------------------------------------------------


@pytest.fixture
def client(db_url, isolate_runtime_config):
    """App with only the settings router and a real master key configured."""
    from src.dashboard.backend.routers.settings import get_session, router

    os.environ["SECRET_ENCRYPTION_KEY"] = generate_master_key()

    engine = create_async_engine(db_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)

    app = FastAPI()
    app.include_router(router)

    async def _session():
        async with maker() as session:
            yield session
            await session.commit()

    app.dependency_overrides[get_session] = _session

    with TestClient(app) as test_client:
        yield test_client

    asyncio.run(engine.dispose())


def test_api_lists_every_credential_as_unset_initially(client):
    body = client.get("/api/settings/credentials").json()

    assert body["encryption_configured"] is True
    assert body["configured_count"] == 0
    assert body["total"] == len(MANAGED_SECRETS)
    assert all(item["is_set"] is False for item in body["items"])
    assert {g["name"] for g in body["groups"]} == {d.group for d in MANAGED_SECRETS}


def test_api_never_returns_a_stored_value(client):
    put = client.put(
        "/api/settings/credentials/OPENAI_API_KEY",
        json={"value": PLAINTEXT, "actor": "tester"},
    )
    assert put.status_code == 200
    assert PLAINTEXT not in put.text

    listed = client.get("/api/settings/credentials")
    assert PLAINTEXT not in listed.text

    item = next(i for i in listed.json()["items"] if i["name"] == "OPENAI_API_KEY")
    assert item["is_set"] is True
    assert item["hint"].endswith("XYZ9")
    assert item["updated_by"] == "tester"


def test_api_rejects_an_unmanaged_name(client):
    response = client.put(
        "/api/settings/credentials/AWS_SECRET_ACCESS_KEY",
        json={"value": "value", "actor": "tester"},
    )

    assert response.status_code == 404
    assert "managed" in response.json()["detail"]


def test_api_rejects_an_empty_value(client):
    """Caught by the request model, before it can reach the store."""
    response = client.put(
        "/api/settings/credentials/OPENAI_API_KEY",
        json={"value": "", "actor": "tester"},
    )

    assert response.status_code == 422


def test_api_rejects_a_whitespace_only_value(client):
    response = client.put(
        "/api/settings/credentials/OPENAI_API_KEY",
        json={"value": "   ", "actor": "tester"},
    )

    assert response.status_code == 422
    assert "empty" in json.dumps(response.json())


def test_api_requires_an_actor(client):
    """Every credential change is attributed, so the actor is not optional."""
    response = client.put(
        "/api/settings/credentials/OPENAI_API_KEY",
        json={"value": PLAINTEXT},
    )

    assert response.status_code == 422


def test_api_delete_clears_the_credential(client):
    client.put(
        "/api/settings/credentials/OPENAI_API_KEY",
        json={"value": PLAINTEXT, "actor": "tester"},
    )

    response = client.delete("/api/settings/credentials/OPENAI_API_KEY", params={"actor": "tester"})

    assert response.status_code == 200
    assert response.json()["is_set"] is False

    listed = client.get("/api/settings/credentials").json()
    assert listed["configured_count"] == 0


def test_api_delete_of_an_unset_credential_is_a_404(client):
    response = client.delete("/api/settings/credentials/OPENAI_API_KEY")

    assert response.status_code == 404


def test_api_readiness_follows_what_is_configured(client):
    before = client.get("/api/settings/readiness").json()
    agents_before = next(f for f in before["features"] if f["key"] == "agents")
    assert agents_before["ready"] is False
    assert agents_before["missing"] == ["OPENAI_API_KEY"]

    client.put(
        "/api/settings/credentials/OPENAI_API_KEY",
        json={"value": PLAINTEXT, "actor": "tester"},
    )

    after = client.get("/api/settings/readiness").json()
    agents_after = next(f for f in after["features"] if f["key"] == "agents")
    assert agents_after["ready"] is True
    assert agents_after["missing"] == []


def test_api_readiness_accepts_free_gemini_key(client):
    client.put(
        "/api/settings/credentials/GEMINI_API_KEY",
        json={"value": "AIzaSyFreeTierKeyTest123456", "actor": "tester"},
    )

    body = client.get("/api/settings/readiness").json()
    agents = next(f for f in body["features"] if f["key"] == "agents")
    assert agents["ready"] is True
    assert agents["missing"] == []
    assert body["active_llm"]["provider"] == "gemini"
    assert body["active_llm"]["model"] == "gemini-helium"


def test_api_outreach_readiness_needs_every_gmail_credential(client):
    for name in ("GMAIL_CLIENT_ID", "GMAIL_CLIENT_SECRET", "GMAIL_REFRESH_TOKEN"):
        client.put(
            f"/api/settings/credentials/{name}",
            json={"value": f"value-for-{name}", "actor": "tester"},
        )

    partial = client.get("/api/settings/readiness").json()
    outreach = next(f for f in partial["features"] if f["key"] == "outreach_send")
    assert outreach["ready"] is False
    assert outreach["missing"] == ["GMAIL_SENDER_ADDRESS"]

    client.put(
        "/api/settings/credentials/GMAIL_SENDER_ADDRESS",
        json={"value": "founder@aerora.example", "actor": "tester"},
    )

    complete = client.get("/api/settings/readiness").json()
    outreach = next(f for f in complete["features"] if f["key"] == "outreach_send")
    assert outreach["ready"] is True


def test_api_discovery_readiness_accepts_any_one_provider(client):
    client.put(
        "/api/settings/credentials/TAVILY_API_KEY",
        json={"value": "tvly-key-value", "actor": "tester"},
    )

    body = client.get("/api/settings/readiness").json()
    discovery = next(f for f in body["features"] if f["key"] == "discovery")

    assert discovery["ready"] is True


def test_api_without_a_master_key_reports_storage_unavailable(db_url):
    """The page must still render and explain itself, not return a 500."""
    from src.dashboard.backend.routers.settings import get_session, router

    saved = os.environ.pop("SECRET_ENCRYPTION_KEY", None)
    engine = create_async_engine(db_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)

    app = FastAPI()
    app.include_router(router)

    async def _session():
        async with maker() as session:
            yield session

    app.dependency_overrides[get_session] = _session

    try:
        with TestClient(app) as test_client:
            body = test_client.get("/api/settings/credentials").json()
            put = test_client.put(
                "/api/settings/credentials/OPENAI_API_KEY",
                json={"value": PLAINTEXT, "actor": "tester"},
            )
    finally:
        if saved is not None:
            os.environ["SECRET_ENCRYPTION_KEY"] = saved
        asyncio.run(engine.dispose())

    assert body["encryption_configured"] is False
    assert "SECRET_ENCRYPTION_KEY" in body["message"]
    assert len(body["items"]) == len(MANAGED_SECRETS)
    assert put.status_code == 503
