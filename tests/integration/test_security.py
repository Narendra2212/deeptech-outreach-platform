"""The doors of the running application."""

import io

import pandas as pd
import pytest
from sqlalchemy import select

from src.core.access import MANY_FAILURES, watch_sign_ins
from src.core.models import AccessEvent, Notification
from src.output.exporter import DataExporter
from tests.integration.conftest import requires_db
from tests.integration.helpers import ok

pytestmark = [pytest.mark.integration, requires_db]


async def test_the_real_application_counts_calls(company):
    visitor = await company.anonymous(**{"X-Forwarded-For": "8.8.4.4"})
    codes = [(await visitor.get("/api/people")).status_code for _ in range(101)]
    assert codes == [401] * 100 + [429]
    # The studio stands behind the same limit.
    assert (await visitor.get("/admin/studio")).status_code == 429
    other = await company.anonymous(**{"X-Forwarded-For": "8.8.4.5"})
    assert (await other.get("/api/people")).status_code == 401


async def test_the_administrator_sees_whether_the_platform_is_safe(company):
    founder, sales = await company("founder"), await company("sales")
    shown = await ok(founder.get("/api/admin/security"))
    checks = {c["name"]: c for c in shown["checks"]}
    assert not checks["Shared key switched off"]["ok"] and checks["Shared key switched off"]["why"]
    assert shown["failed_today"] == 0 and shown["locked"] == []
    for _ in range(5):
        bad = {"email": "sales.one@example.com", "password": "not the password"}
        await (await company.anonymous()).post("/api/auth/login", json=bad)
    shown = await ok(founder.get("/api/admin/security"))
    assert shown["failed_today"] == 5 and shown["locked"] == ["sales.one@example.com"]
    assert (await sales.get("/api/admin/security")).status_code == 403


async def test_many_failed_sign_ins_are_pointed_out_once_a_day(company, maker):
    await company("founder"), await company("sales")

    async def failures(session, n):
        session.add_all(
            AccessEvent(kind="sign_in", email="a@b.example", ok=False, address=f"8.8.8.{i % 2}")
            for i in range(n)
        )
        await session.commit()

    async with maker() as session:
        await failures(session, MANY_FAILURES - 1)
        assert (await watch_sign_ins(session))["told"] == 0
        await failures(session, 1)
        assert (await watch_sign_ins(session))["told"] == 1
        await session.commit()
        assert (await watch_sign_ins(session))["told"] == 0
        notice = await session.scalar(select(Notification).where(Notification.kind == "security"))
        assert "20 failed sign-ins" in notice.message and "2 addresses" in notice.message


async def test_an_export_does_not_run_as_a_formula():
    rows = [{"name": "=HYPERLINK(1)", "score": -3, "city": "Pune"}]
    for make, read in (("to_csv", pd.read_csv), ("to_excel", pd.read_excel)):
        reply = await getattr(DataExporter(None), make)(rows)
        content = b"".join([part async for part in reply.body_iterator])
        row = read(io.BytesIO(content)).iloc[0]
        assert (row["name"], row["score"], row["city"]) == ("'=HYPERLINK(1)", -3, "Pune")
