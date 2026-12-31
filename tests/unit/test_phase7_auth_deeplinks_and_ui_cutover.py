"""Phase 7 TDD suite: React /app/ auth deep-links, PRIMARY_UI_PATH cutover & ops runbook."""

from __future__ import annotations

import pathlib

import yaml

from src.config.settings import Settings
from src.core.account_mail import address_of


def test_account_mail_address_of_respects_primary_ui_path() -> None:
    s_legacy = Settings(public_base_url="https://growth.aeroradynamics.in", primary_ui_path="/ui")
    assert address_of(s_legacy, "join/tok123") == "https://growth.aeroradynamics.in/ui/#/join/tok123"

    s_react = Settings(public_base_url="https://growth.aeroradynamics.in", primary_ui_path="/app")
    assert address_of(s_react, "join/tok123") == "https://growth.aeroradynamics.in/app/join/tok123"
    assert address_of(s_react, "reset/rst456") == "https://growth.aeroradynamics.in/app/reset/rst456"
    assert address_of(s_react, "confirm/cfm789") == "https://growth.aeroradynamics.in/app/confirm/cfm789"

    s_rel = Settings(public_base_url="", primary_ui_path="/app")
    assert address_of(s_rel, "join/tok123") == "/app/join/tok123"


def test_prod_compose_sets_primary_ui_path_to_react_app() -> None:
    compose = yaml.safe_load(
        pathlib.Path("docker/docker-compose.prod.yml").read_text(encoding="utf-8")
    )
    api_env = compose["services"]["api"]["environment"]
    assert any(
        "PRIMARY_UI_PATH" in entry and "/app" in entry for entry in api_env
    ), "docker-compose.prod.yml api service must set PRIMARY_UI_PATH=/app"


def test_react_login_gate_supports_join_reset_and_confirm_deeplinks() -> None:
    src = pathlib.Path("frontend/src/features/auth/LoginGate.tsx").read_text(encoding="utf-8")
    for endpoint in (
        "/api/auth/invitation",
        "/api/auth/join",
        "/api/auth/reset",
        "/api/auth/confirm",
    ):
        assert endpoint in src, f"LoginGate.tsx missing auth deep-link call to {endpoint}"


def test_production_architecture_and_ops_runbook_exists_with_rollback_toggles() -> None:
    runbook = pathlib.Path("docs_rs/14_PRODUCTION_ARCHITECTURE_AND_OPS_RUNBOOK.md")
    assert runbook.is_file(), "Missing docs_rs/14_PRODUCTION_ARCHITECTURE_AND_OPS_RUNBOOK.md"
    text = runbook.read_text(encoding="utf-8")
    for key in (
        "agent-service",
        "content-studio",
        "CAMPAIGNS_V2_DISPATCH_ENABLED",
        "CONTENT_STUDIO_MODE",
        "PRIMARY_UI_PATH",
        "AMBIGUOUS",
    ):
        assert key in text, f"Ops runbook missing critical section: {key}"
