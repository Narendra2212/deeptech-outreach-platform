"""Roles, permissions, and which permission each API path needs.

A permission is ``<module>.<action>``. Actions:

* ``read``    see records
* ``write``   create and change drafts and working records
* ``approve`` give the human authority an action is waiting for

``approve`` never follows from ``write``. Someone who can draft a purchase order
should not, by that fact alone, be able to commit the company to it.
"""

from __future__ import annotations

import re

MODULES = (
    "fundraising",
    "sales",
    "marketing",
    "finance",
    "spending",
    "tax",
    "procurement",
    "inventory",
    "manufacturing",
    "projects",
    "documents",
    "compliance",
    "agents",
    "reports",
    "settings",
    "admin",
)
ACTIONS = ("read", "write", "approve")
ALL_PERMISSIONS = frozenset(f"{m}.{a}" for m in MODULES for a in ACTIONS)


def _all(*modules: str) -> set[str]:
    return {f"{m}.{a}" for m in modules for a in ACTIONS}


def _rw(*modules: str) -> set[str]:
    return {f"{m}.{a}" for m in modules for a in ("read", "write")}


def _r(*modules: str) -> set[str]:
    return {f"{m}.read" for m in modules}


#: Customer and supplier portal roles are deliberately absent. They need
#: record-level isolation that does not exist, and a role that implied it would
#: be worse than none.
ROLES: dict[str, frozenset[str]] = {
    "founder": ALL_PERMISSIONS,
    # Runs the system; does not get to commit the company's money or word.
    "administrator": frozenset(_all("settings", "admin") | _r(*MODULES)),
    "finance": frozenset(
        _all("finance", "spending")
        | {"tax.read", "tax.write"}
        | _rw("documents", "compliance", "reports")
        | _r("procurement", "inventory", "sales", "projects", "agents")
    ),
    "fundraising": frozenset(
        _rw("fundraising", "documents", "agents", "reports") | _r("finance", "projects")
    ),
    "sales": frozenset(
        _rw("sales", "agents", "reports") | _r("marketing", "projects", "inventory")
    ),
    "sales_manager": frozenset(
        _all("sales")
        | _rw("agents", "documents", "reports")
        | _r("marketing", "projects", "inventory")
    ),
    # Prepares content. A founder approves what is said in public.
    "marketing": frozenset(_rw("marketing", "agents", "reports") | _r("sales")),
    "procurement": frozenset(
        _rw("spending", "procurement", "documents", "reports")
        | _r("inventory", "manufacturing", "projects")
    ),
    "engineering": frozenset(
        _rw("projects", "spending", "manufacturing", "reports")
        | _r("documents", "inventory", "procurement", "sales")
    ),
    "project_manager": frozenset(
        _all("projects")
        | _rw("spending", "documents", "reports")
        | _r("sales", "procurement", "inventory", "manufacturing")
    ),
    "manufacturing": frozenset(
        _rw("spending", "manufacturing", "inventory", "reports") | _r("projects", "procurement")
    ),
    "quality": frozenset(
        {"manufacturing.read", "manufacturing.approve", "inventory.read", "projects.read"}
        | _rw("reports")
    ),
    "advisor": frozenset(_r("fundraising", "sales", "finance", "projects")),
    # Checks rates and closes the monthly tax papers. Changes no figures.
    "accountant": frozenset(
        _r("finance", "spending", "documents", "procurement", "inventory")
        | {"tax.read", "tax.approve"}
    ),
    "compliance": frozenset(_rw("compliance", "documents", "reports")),
    # An outside accountant, company secretary, lawyer or consultant. Sees only
    # the obligations they are named as reviewer of.
    "professional": frozenset({"compliance.read", "compliance.approve"}),
}


def permissions_for(roles: list[str]) -> frozenset[str]:
    """Union of permissions over a set of roles. Unknown roles grant nothing."""
    granted: set[str] = set()
    for role in roles:
        granted |= ROLES.get(role, frozenset())
    return frozenset(granted)


#: Signed in is enough. Everything here returns the caller's own records, or
#: filters by the caller's permissions itself.
SIGNED_IN = "*"

#: First match wins, so specific rules come before general ones.
_RULES: list[tuple[str, str, str]] = [
    # (method pattern, path pattern, permission)
    (r".*", r"/api/auth/.*", SIGNED_IN),
    (
        r".*",
        r"/api/(tasks|notifications|meetings|approvals|search|overview|people|teams|access)(/.*)?",
        SIGNED_IN,
    ),
    (r"GET", r"/api/settings/readiness", SIGNED_IN),
    (r"GET", r"/api/skills(/.*)?", SIGNED_IN),
    (r"GET", r"/api/admin(/.*)?", "admin.read"),
    (r".*", r"/api/admin(/.*)?", "admin.write"),
    (r"GET", r"/api/settings(/.*)?", "settings.read"),
    (r".*", r"/api/settings(/.*)?", "settings.write"),
    (r"POST", r"/api/finance/.*/(approve|reject)", "finance.approve"),
    (r"GET", r"/api/finance(/.*)?", "finance.read"),
    # Modelling a round computes and stores nothing.
    (r"POST", r"/api/finance/round-model", "finance.read"),
    (r".*", r"/api/finance(/.*)?", "finance.write"),
    (
        r"POST",
        r"/api/fundraising/(messages/.*/(approve|reserve-send|gmail-draft)|files/.*/access)",
        "fundraising.approve",
    ),
    (r"GET", r"/api/(fundraising|grants|company)(/.*)?", "fundraising.read"),
    (r".*", r"/api/(fundraising|grants|company)(/.*)?", "fundraising.write"),
    # Shared by sales and fundraising. Each route checks the audience's own area.
    (
        r".*",
        r"/api/(campaigns|suppressions|sending-modes|automations|directory|papers)(/.*)?",
        SIGNED_IN,
    ),
    # Layered v2 API (Email Campaigns, Mail Channels, Unified Agents, CRM,
    # Fundraising, Grants, Discovery — fine-grained RBAC + AI guardrails
    # enforced via PoliciesGuard require_policy).
    (
        r".*",
        r"/api/v2/(campaigns|suppressions|sending-modes|channels|agents|crm|fundraising|grants|discovery)(/.*)?",
        SIGNED_IN,
    ),
    (r"POST", r"/api/agents/runs/.*/(review|approve|reject)", "agents.approve"),
    (r"POST", r"/api/agents/history/.*/review", "agents.approve"),
    (r"GET", r"/api/agents(/.*)?", "agents.read"),
    (r".*", r"/api/agents(/.*)?", "agents.write"),
    (r"POST", r"/api/sales/messages/.*/(approve|reserve-send|gmail-draft)", "sales.approve"),
    (r"GET", r"/api/sales(/.*)?", "sales.read"),
    (r".*", r"/api/sales(/.*)?", "sales.write"),
    (r"GET", r"/api/marketing(/.*)?", "marketing.read"),
    (r"POST", r"/api/marketing/studio/open", "marketing.read"),
    (r".*", r"/api/marketing(/.*)?", "marketing.write"),
    # Cash, salaries and other monthly costs are for finance alone.
    (r"GET", r"/api/spending/(outlook|balances|monthly-costs)(/.*)?", "finance.read"),
    (r".*", r"/api/spending/(outlook|balances|monthly-costs)(/.*)?", "finance.write"),
    (r".*", r"/api/spending/bills/[^/]+/payments(/.*)?", "finance.write"),
    (r"GET", r"/api/spending(/.*)?", "spending.read"),
    (r".*", r"/api/spending(/.*)?", "spending.write"),
    (r"GET", r"/api/workflows(/.*)?", "settings.read"),
    (r".*", r"/api/workflows(/.*)?", "settings.write"),
    (r"GET", r"/api/banking(/.*)?", "finance.read"),
    (r".*", r"/api/banking(/.*)?", "finance.write"),
    (r"POST", r"/api/tax/(rates/[^/]+/confirm|papers/[^/]+/reopen)", "tax.approve"),
    (r"GET", r"/api/tax(/.*)?", "tax.read"),
    (r".*", r"/api/tax(/.*)?", "tax.write"),
    (r"PUT", r"/api/projects/milestones/[^/]+/investor-note", "projects.approve"),
    (r"GET", r"/api/projects(/.*)?", "projects.read"),
    (r".*", r"/api/projects(/.*)?", "projects.write"),
    # A confidential document is further limited to the people named on it.
    (r"GET", r"/api/documents(/.*)?", "documents.read"),
    (r".*", r"/api/documents(/.*)?", "documents.write"),
    (r"POST", r"/api/compliance/.*/review", "compliance.approve"),
    (r"GET", r"/api/compliance(/.*)?", "compliance.read"),
    (r".*", r"/api/compliance(/.*)?", "compliance.write"),
    # Every internal role may open the weekly report; it shows each its own parts.
    (r"POST", r"/api/reports/.*/review", "reports.approve"),
    (r"GET", r"/api/reports(/.*)?", "reports.read"),
    (r".*", r"/api/reports(/.*)?", "reports.write"),
    # The ERP router checks per document type; this is the floor.
    (r".*", r"/api/erp(/.*)?", SIGNED_IN),
    (r"GET", r"/api/(opportunities|investors|crm|export)(/.*)?", "fundraising.read"),
    (r".*", r"/api/(opportunities|investors|crm|export)(/.*)?", "fundraising.write"),
]
_COMPILED = [(re.compile(m), re.compile(p), perm) for m, p, perm in _RULES]


def required_permission(method: str, path: str) -> str | None:
    """The permission a request needs, or ``None`` if no rule covers it.

    ``None`` means *deny*. A new route nobody classified must fail closed; a
    test asserts every registered route has a rule.
    """
    for method_re, path_re, permission in _COMPILED:
        if method_re.fullmatch(method) and path_re.fullmatch(path):
            return permission
    return None
