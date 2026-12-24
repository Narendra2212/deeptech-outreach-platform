"""How the ERPNext client reports trouble, without needing an ERPNext."""

import httpx
import pytest

from src.core.approvals import KNOWN_ACTIONS, fingerprint
from src.documents import service as documents
from src.erp.client import ErpClient, ErpError, ErpUnavailableError
from src.erp.controlled import CONTROLLED, action_for, content_of
from src.grants import applications
from src.investors import dataroom
from src.marketing import service as content
from src.outreach import campaigns, policy
from src.projects import service as projects
from src.sales.documents import ISSUE_ACTION
from src.spending import service as spending
from src.tax import service as tax


def client_answering(*answers):
    """A client whose requests are answered in turn; returns it and its request log."""
    client = ErpClient("https://erp.example.com", "k", "s")
    remaining, seen = list(answers), []

    def handle(request):
        seen.append(request)
        answer = remaining.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    client._http = httpx.AsyncClient(
        base_url="https://erp.example.com", transport=httpx.MockTransport(handle)
    )
    return client, seen


BUSY = httpx.Response(500, json={"exception": "x: Record changed; try restarting transaction"})


async def test_a_rolled_back_request_is_repeated():
    client, seen = client_answering(BUSY, httpx.Response(200, json={"data": {"name": "A"}}))
    assert (await client.insert("Item", {}))["name"] == "A"
    assert len(seen) == 2


@pytest.mark.parametrize("answer", [httpx.ReadTimeout("slow"), httpx.Response(504)])
async def test_an_unknown_outcome_is_never_repeated(answer):
    client, seen = client_answering(answer)
    with pytest.raises(ErpUnavailableError):
        await client.insert("Payment Entry", {})
    assert len(seen) == 1


async def test_the_reason_is_shown_without_markup():
    body = {
        "_server_messages": '["{\\"message\\": \\"Row 1: <b>Account</b> is &lt;missing&gt;\\"}"]'
    }
    client, _ = client_answering(httpx.Response(417, json=body))
    with pytest.raises(ErpError, match="^Row 1: Account is <missing>$"):
        await client.get("Item", "x")


async def test_names_cannot_escape_their_path():
    client, seen = client_answering(httpx.Response(200, json={"data": {}}))
    await client.get("Item", "../../method/frappe.client.delete?x")
    assert seen[0].url.raw_path.startswith(b"/api/resource/Item/..%2F..%2Fmethod")


def test_an_approval_covers_table_rows_but_not_bookkeeping():
    doc = {"name": "PO-1", "modified": "1", "items": [{"name": "r", "qty": 1, "modified": "1"}]}
    same = {**doc, "modified": "2", "items": [{"name": "r", "qty": 1, "modified": "2"}]}
    more = {**doc, "items": [{"name": "r", "qty": 2, "modified": "1"}]}
    assert fingerprint(content_of(doc)) == fingerprint(content_of(same))
    assert fingerprint(content_of(doc)) != fingerprint(content_of(more))


def test_every_approvable_action_can_have_a_policy():
    assert set(KNOWN_ACTIONS) == {
        ISSUE_ACTION,
        campaigns.START,
        dataroom.SHARE,
        applications.SUBMIT,
        policy.AUTONOMY,
        content.ACTION,
        documents.SIGN,
        projects.COMPLETE,
        spending.BILL,
        spending.BUDGET,
        spending.PURCHASE,
        tax.PAPER,
        *(action_for(d) for d in CONTROLLED),
    }
