"""Applies the SQL files in sql/, in order, when any of them is new or has changed.

Each file can be run again (IF NOT EXISTS, CREATE OR REPLACE). They are still not run when
nothing changed: their locks would collide with pages and jobs using the tables, since every
API and worker process calls this when it starts. An advisory lock lets one process do the work.
"""

import hashlib
from pathlib import Path

from .db import SCHEMA, conn

SQL_DIR = Path(__file__).parent / "sql"


def run(force: bool = False) -> list[str]:
    files = sorted(SQL_DIR.glob("*.sql"))
    texts = [f.read_text() for f in files]
    wanted = hashlib.sha256("\n".join(texts).encode()).hexdigest()
    with conn() as c:
        # Released when this transaction ends, however it ends.
        c.execute("SELECT pg_advisory_xact_lock(727274)")
        c.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
        c.execute("CREATE TABLE IF NOT EXISTS schema_state (applied text PRIMARY KEY)")
        held = c.execute("SELECT applied FROM schema_state").fetchone()
        if held and held["applied"] == wanted and not force:
            return []
        for text in texts:
            c.execute(text)
        c.execute("DELETE FROM schema_state")
        c.execute("INSERT INTO schema_state VALUES (%s)", (wanted,))
    return [f.name for f in files]
