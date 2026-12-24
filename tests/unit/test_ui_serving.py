"""Tests for serving the operator interface.

The interface is static files served by the API process. Two things can break
silently and are checked here: an asset path in the markup that does not exist
on disk, and the API-key middleware locking out the very page an operator needs
in order to supply the key.

``TestClient`` is used without its context manager throughout, so the
application lifespan (which connects to PostgreSQL and loads credentials) does
not run. These tests are about routing and files, not startup.
"""

import re

import pytest
from fastapi.testclient import TestClient

from src.dashboard.backend.main import FRONTEND_DIR, app, settings as app_settings


@pytest.fixture
def client():
    return TestClient(app, follow_redirects=False)


def test_frontend_directory_ships_with_the_package():
    assert FRONTEND_DIR.is_dir()
    assert (FRONTEND_DIR / "index.html").is_file()


def test_every_asset_referenced_by_the_page_exists():
    """A mistyped path renders a blank panel with nothing in the server log."""
    markup = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
    referenced = set(re.findall(r'(?:href|src)="(/ui/[^"]+)"', markup))

    assert referenced, "index.html references no /ui assets; the mount is unused"

    missing = [
        path for path in referenced if not (FRONTEND_DIR / path.removeprefix("/ui/")).is_file()
    ]
    assert missing == []


def test_every_view_imported_by_the_shell_exists():
    """The shell imports one module per tab; a missing one breaks the whole app."""
    shell = (FRONTEND_DIR / "js" / "app.js").read_text(encoding="utf-8")
    imports = re.findall(r"from '(\./[^']+)'", shell)

    assert imports
    missing = [
        path for path in imports if not (FRONTEND_DIR / "js" / path.removeprefix("./")).is_file()
    ]
    assert missing == []


def test_every_tab_in_the_markup_has_a_view_registered():
    """A tab with no handler would route to Overview without explanation."""
    markup = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
    shell = (FRONTEND_DIR / "js" / "app.js").read_text(encoding="utf-8")

    tabs = set(re.findall(r'data-view="([a-z]+)"', markup))
    registered = set(re.findall(r"^\s{2}([a-z]+): render", shell, flags=re.MULTILINE))

    # The account page is opened from the person's own name, not from a tab.
    assert 'id="who" href="#/account"' in markup
    assert tabs
    assert tabs | {"account"} == registered


def test_index_is_served_at_the_ui_root(client):
    response = client.get("/ui/")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "DeepTech Outreach Platform" in response.text


def test_root_redirects_to_the_interface(client):
    response = client.get("/")

    assert response.status_code == 307
    assert response.headers["location"] == "/ui/"


def test_static_assets_are_served(client):
    assert client.get("/ui/css/app.css").status_code == 200
    assert client.get("/ui/js/app.js").status_code == 200
    assert client.get("/ui/js/views/settings.js").status_code == 200


def test_unknown_asset_is_a_404_not_the_index(client):
    """Returning index.html for a missing .js would surface as a syntax error."""
    response = client.get("/ui/js/does-not-exist.js")

    assert response.status_code == 404


@pytest.fixture
def guarded(monkeypatch, client):
    """Simulate a deployment with API_KEY configured."""
    monkeypatch.setattr(app_settings, "api_key", "the-configured-key")
    return client


def test_interface_loads_without_an_api_key(guarded):
    """Otherwise there is no way to enter the key in the first place."""
    assert guarded.get("/ui/").status_code == 200
    assert guarded.get("/ui/js/app.js").status_code == 200
    assert guarded.get("/").status_code == 307
    assert guarded.get("/health").status_code == 200


def test_api_routes_still_require_the_key(guarded):
    """Opening the static bundle must not open the data behind it."""
    assert guarded.get("/api/settings/credentials").status_code == 401
    assert guarded.get("/api/settings/readiness").status_code == 401
    assert guarded.get("/api/skills").status_code == 401


@pytest.mark.parametrize("path", ["/uiadmin", "/ui-internal/keys", "/uix"])
def test_a_path_merely_starting_with_ui_is_not_public(guarded, path):
    """The exemption is the ``/ui/`` subtree, not any path beginning with "ui"."""
    assert guarded.get(path).status_code == 401
