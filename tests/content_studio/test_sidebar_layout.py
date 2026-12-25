"""Layout smoke test for the sidebar (spec task 12.7).

Covers R2.13: every admin page carries the signed-in name, role and sign-out control, and the
active entry is marked. Exercised at the renderer rather than over HTTP, because test_growth.py
already covers the HTTP surface for these pages.
"""

import pytest

from src.content_studio import nav, ui
from src.content_studio.auth import CURRENT_USER, REQUEST_CTX, ROLE_RANK, RequestCtx

Q = chr(34)


@pytest.fixture(autouse=True)
def _reset_identity():
    """These tests set a fake signed-in user (id 7) that exists in no table. Left set, it leaks
    into later test files, whose audit writes then fail on the users foreign key."""
    yield
    CURRENT_USER.set(None)
    REQUEST_CTX.set(None)


def _render(role, path, active, pending=0):
    CURRENT_USER.set({"id": 7, "email": "t@aeroradynamics.in", "name": "Tester", "role": role})
    REQUEST_CTX.set(RequestCtx(path, frozenset()))
    return ui.admin_page("Title", "<p>body</p>", active=active, pending=pending)


@pytest.mark.parametrize(
    "key,href,role",
    [
        ("pipeline", "/admin/pipeline", "viewer"),
        ("studio", "/admin/studio", "editor"),
        ("approvals", "/approvals", "editor"),
        ("industry_news", "/admin/industry-news", "viewer"),
        ("jobs", "/admin/jobs", "admin"),
        ("notifications", "/admin/notifications", "viewer"),
        ("workspaces", "/admin/workspaces", "viewer"),
    ],
)
def test_each_first_party_page_renders_and_marks_itself_active(key, href, role):
    page = _render(role, href, key)
    assert "<nav id=sidebar" in page
    assert "aria-current=" + Q + "page" + Q in page, key
    assert "<p>body</p>" in page


def test_layout_carries_identity_and_sign_out():
    page = _render("owner", "/admin/pipeline", "pipeline")
    assert "Tester" in page
    assert "owner" in page
    assert "/logout" in page
    assert "Content studio" in page


def test_unauthenticated_render_does_not_raise_and_shows_no_identity():
    CURRENT_USER.set(None)
    REQUEST_CTX.set(None)
    page = ui.admin_page("T", "<p>b</p>")
    assert "class=whoami" not in page
    assert "<nav id=sidebar" in page


def test_exactly_one_entry_is_active():
    page = _render("owner", "/approvals", "approvals")
    assert page.count("aria-current=" + Q + "page" + Q) == 1


def test_a_person_sees_only_the_pages_their_role_reaches():
    seen = {}
    for role in ROLE_RANK:
        groups, _ = nav.build_nav(role, pending=0)
        seen[role] = {item.key for group in groups for item in group.items}
        assert all(group.items for group in groups)
    assert "jobs" not in seen["editor"] and "jobs" in seen["admin"]
    assert seen["viewer"] <= seen["editor"] <= seen["manager"] <= seen["admin"] <= seen["owner"]
