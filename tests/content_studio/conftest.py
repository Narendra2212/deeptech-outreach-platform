"""The studio's own tests: everything runs in its schema of the test database."""

import os
import tempfile

import pytest

from tests.integration.conftest import DATABASE_URL, DB_AVAILABLE

os.environ.setdefault("CONTENT_STUDIO_DB_URL", DATABASE_URL)
# Files the tests make never land in the project.
os.environ.setdefault("MEDIA_ROOT", tempfile.mkdtemp(prefix="studio-media-"))
# No speech model is fetched, so a run gives the same result with and without the internet.
os.environ["HF_HUB_OFFLINE"] = "1"

if not DB_AVAILABLE:
    collect_ignore_glob = ["test_*.py"]


@pytest.fixture(scope="session", autouse=True)
def _studio_tables():
    from src.content_studio import migrate

    migrate.run()


@pytest.fixture(autouse=True)
def _no_other_organisation_owns_news():
    """Tests delete the organisations they made; the news sources seeded for those go first."""
    from src.content_studio.db import q

    q("DELETE FROM industry_news_sources WHERE org_id <> 1")
