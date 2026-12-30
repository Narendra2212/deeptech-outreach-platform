"""The studio's own schema in the platform's database, reached with pooled SQL."""

import os
import threading
from contextlib import contextmanager

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row

try:
    from psycopg_pool import ConnectionPool as _ConnectionPool
except ImportError:  # pragma: no cover - optional fallback in minimal test envs
    _ConnectionPool = None  # type: ignore[assignment]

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

_pool_lock = threading.Lock()
_pool = None


def get_pool():
    """Return a lazily initialized bounded psycopg_pool.ConnectionPool (or None if unavailable)."""
    global _pool
    if _ConnectionPool is None:
        return None
    if _pool is not None:
        return _pool
    with _pool_lock:
        if _pool is None:
            min_size = int(os.getenv("CONTENT_STUDIO_DB_POOL_MIN", "1"))
            max_size = int(os.getenv("CONTENT_STUDIO_DB_POOL_MAX", "10"))
            _pool = _ConnectionPool(
                conninfo=DSN,
                min_size=min_size,
                max_size=max_size,
                kwargs={"row_factory": dict_row},
                open=True,
            )
    return _pool


def close_pool() -> None:
    """Close the studio connection pool cleanly on process shutdown."""
    global _pool
    with _pool_lock:
        if _pool is not None:
            try:
                _pool.close()
            finally:
                _pool = None


@contextmanager
def conn():
    pool = get_pool()
    if pool is not None:
        with pool.connection() as c:
            yield c
        return
    with psycopg.connect(DSN, row_factory=dict_row) as c:
        yield c


def q(sql, params=None):
    """Run one statement on a pooled connection and return the rows.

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
    """One pooled connection and one transaction, for statements that must all land or none of them.

    with tx() as c:
        row = tone(c, "UPDATE ... RETURNING *", (...))
        tq(c, "INSERT INTO ...", (...))
    """
    with conn() as c, c.transaction():
        yield c


def tq(c, sql, params=None):
    """`q`, against a caller-held connection inside `tx()`."""
    cur = c.execute(sql, params or ())
    return cur.fetchall() if cur.description else []


def tone(c, sql, params=None):
    """`one`, against a caller-held connection inside `tx()`."""
    rows = tq(c, sql, params)
    return rows[0] if rows else None
