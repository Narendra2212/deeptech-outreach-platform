"""The studio's own schema in the platform's database, reached with plain SQL."""

import os
from contextlib import contextmanager

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row

#: Every table of the studio lives here, apart from the platform's own tables.
SCHEMA = "content_studio"


def _dsn() -> str:
    url = os.getenv("CONTENT_STUDIO_DB_URL", "").strip()
    if not url:
        from src.config.settings import get_settings

        url = str(get_settings().database_url)
    scheme, _, rest = url.partition("://")
    parts = conninfo_to_dict(f"{scheme.split('+')[0]}://{rest}")
    parts["options"] = f"{parts.get('options') or ''} -c search_path={SCHEMA}".strip()
    return make_conninfo(**parts)


DSN = _dsn()


@contextmanager
def conn():
    with psycopg.connect(DSN, row_factory=dict_row) as c:
        yield c


def q(sql, params=None):
    """Run one statement on its own connection and return the rows.

    `params or ()` always passes a tuple, so a literal percent sign has to be written `%%`,
    as in `LIKE 'prefix%%'`.
    """
    with conn() as c:
        cur = c.execute(sql, params or ())
        return cur.fetchall() if cur.description else []


def one(sql, params=None):
    rows = q(sql, params)
    return rows[0] if rows else None


@contextmanager
def tx():
    """One connection and one transaction, for statements that must all land or none of them.

    with tx() as c:
        row = tone(c, "UPDATE ... RETURNING *", (...))
        tq(c, "INSERT INTO ...", (...))
    """
    with psycopg.connect(DSN, row_factory=dict_row) as c, c.transaction():
        yield c


def tq(c, sql, params=None):
    """`q`, against a caller-held connection inside `tx()`."""
    cur = c.execute(sql, params or ())
    return cur.fetchall() if cur.description else []


def tone(c, sql, params=None):
    """`one`, against a caller-held connection inside `tx()`."""
    rows = tq(c, sql, params)
    return rows[0] if rows else None
