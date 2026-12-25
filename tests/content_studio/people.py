"""Studio people for tests. Outside tests only the platform creates them (gateway.py)."""

from src.content_studio.db import q


def bootstrap_owner() -> None:
    q("""INSERT INTO users (email, name, role) VALUES ('admin', 'Admin', 'owner')
         ON CONFLICT DO NOTHING""")


def routes(application) -> list:
    """Every route of the studio, in the order the app tries them."""
    found = []
    for route in application.routes:
        inner = getattr(route, "original_router", None)
        found.extend(inner.routes if inner is not None else [route])
    return found
