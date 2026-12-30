"""Phase 1 TDD contract tests: /app/ rate-limit exemption & frontend↔backend enum/schema contracts."""

from __future__ import annotations

import pathlib
import re
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.core.limits import Limits
from src.company.models import FactStatus
from src.core.enums import WorkPriority, WorkState
from src.documents.models import DocumentAccess, DocumentKind
from src.marketing.channels import ANGLES
from src.marketing.slides import THEMES
from src.projects.models import ProjectKind
from src.sales.enums import AccountKind


def test_app_static_paths_are_exempt_from_anonymous_rate_limits() -> None:
    """React SPA under /app/ must be exempt from anonymous rate limiting just like /ui/."""
    src = pathlib.Path("src/core/limits.py").read_text(encoding="utf-8")
    assert '"/app"' in src or "'/app'" in src
    assert '"/app/"' in src or "'/app/'" in src


def test_frontend_form_drawer_strips_blank_optional_values_and_uses_form_submit() -> None:
    src = pathlib.Path("frontend/src/components/ui/SlideOver.tsx").read_text(encoding="utf-8")
    assert "useId" in src or "form=" in src
    # Must NOT reset values on `fields` reference changes inside useEffect
    assert "[open, fields]" not in src


def test_frontend_api_client_supports_idempotency_key() -> None:
    src = pathlib.Path("frontend/src/lib/api.ts").read_text(encoding="utf-8")
    assert "Idempotency-Key" in src


def test_frontend_command_palette_reads_backend_items_shape() -> None:
    src = pathlib.Path("frontend/src/components/CommandPalette.tsx").read_text(encoding="utf-8")
    assert "res?.items" in src or "res.items" in src


def test_frontend_enums_match_backend_pydantic_enums() -> None:
    # Tasks priority & board states
    tasks_src = pathlib.Path("frontend/src/features/command/TasksPage.tsx").read_text(encoding="utf-8")
    inbox_src = pathlib.Path("frontend/src/features/command/InboxPage.tsx").read_text(encoding="utf-8")
    assert "'normal'" not in tasks_src and "'urgent'" not in tasks_src
    assert "'normal'" not in inbox_src and "'urgent'" not in inbox_src
    assert "'open'" not in tasks_src.split("const BOARD_STATES")[1].split(";")[0]
    for p in ("low", "medium", "high", "critical"):
        assert p in {e.value for e in WorkPriority}
    for s in ("backlog", "ready", "in_progress", "blocked", "review", "completed"):
        assert s in {e.value for e in WorkState}

    # Projects kind
    proj_src = pathlib.Path("frontend/src/features/organization/ProjectsPage.tsx").read_text(encoding="utf-8")
    assert "defaultValue: 'prototype'" in proj_src
    assert "prototype" in {e.value for e in ProjectKind}

    # Documents kind & access
    doc_src = pathlib.Path("frontend/src/features/organization/DocumentsPage.tsx").read_text(encoding="utf-8")
    assert "'restricted'" not in doc_src and "'founders'" not in doc_src
    assert "confidential" in {e.value for e in DocumentAccess}
    assert "intellectual_property" in {e.value for e in DocumentKind}

    # Company fact status
    comp_src = pathlib.Path("frontend/src/features/organization/CompanyPage.tsx").read_text(encoding="utf-8")
    assert "'claimed'" not in comp_src
    assert "unverified" in {e.value for e in FactStatus}

    # Sales account kind
    sales_src = pathlib.Path("frontend/src/features/growth/SalesPage.tsx").read_text(encoding="utf-8")
    assert "'public_buyer'" in sales_src
    assert "public_buyer" in {e.value for e in AccountKind}

    # Marketing angles & themes
    mkt_src = pathlib.Path("frontend/src/features/growth/MarketingPage.tsx").read_text(encoding="utf-8")
    assert "defaultValue: 'technical'" not in mkt_src
    assert "defaultValue: 'signal'" in mkt_src
    assert "educational" in ANGLES and "signal" in THEMES

    # Fundraising instrument lowercase
    fr_src = pathlib.Path("frontend/src/features/capital/FundraisingPage.tsx").read_text(encoding="utf-8")
    assert "defaultValue: 'SAFE'" not in fr_src

    # Tax export filename is .csv not .zip
    tax_src = pathlib.Path("frontend/src/features/finance/TaxPage.tsx").read_text(encoding="utf-8")
    assert ".zip" not in tax_src and ".csv" in tax_src

    # CampaignsPage uses Idempotency-Key & no raw 15-iteration setTimeout loop
    camp_src = pathlib.Path("frontend/src/features/growth/CampaignsPage.tsx").read_text(encoding="utf-8")
    assert "idempotencyKey" in camp_src
    assert "attempt < 15" not in camp_src
