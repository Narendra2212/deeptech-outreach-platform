"""Bank lines through a bank's own authorised service.

Read-only: the client can only ask for transactions. It has no code for paying,
and never asks for a banking password, a PIN or an OTP. Another provider needs
one more class with the same ``lines`` method.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from src.banking.statements import Line
from src.config.settings import Settings

INDIA = ZoneInfo("Asia/Kolkata")
PAGE = 100
#: 20,000 lines. A company that has more in one run has another problem.
MOST_PAGES = 200


class FeedError(RuntimeError):
    """The bank's service did not answer as it should. Nothing was recorded."""


class FeedNotConfiguredError(FeedError):
    """No bank connection has been set up."""


class RazorpayX:
    """Transactions of one RazorpayX or connected current account."""

    name = "RazorpayX"

    def __init__(
        self,
        key: str,
        secret: str,
        account_number: str,
        *,
        base_url: str = "https://api.razorpay.com",
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._account = account_number
        self._http = {"base_url": base_url, "auth": (key, secret), "timeout": 30,
                      "transport": transport}  # fmt: skip

    async def lines(self, since: date, until: date) -> list[Line]:
        """Every transaction in the period, oldest first."""
        start = datetime.combine(since, time(), INDIA)
        end = datetime.combine(until + timedelta(days=1), time(), INDIA)
        found: dict[str, dict[str, Any]] = {}
        async with httpx.AsyncClient(**self._http) as http:
            for number in range(MOST_PAGES):
                items = await self._page(http, start, end, number * PAGE)
                for item in items:
                    # Lines move between pages while new ones arrive.
                    found[str(item.get("id") or "")] = item
                if len(items) < PAGE:
                    break
            else:
                raise FeedError("The period has too many transactions. Import a statement instead.")
        # The service lists the newest first; the balance follows this order.
        return [_line(key, item) for key, item in reversed(found.items())]

    async def _page(
        self, http: httpx.AsyncClient, start: datetime, end: datetime, skip: int
    ) -> list[dict[str, Any]]:
        query = {"account_number": self._account, "count": PAGE, "skip": skip,
                 "from": int(start.timestamp()), "to": int(end.timestamp()) - 1}  # fmt: skip
        try:
            reply = await http.get("/v1/transactions", params=query)
        except httpx.HTTPError as exc:
            # The address holds the account number, so it is not repeated.
            raise FeedError(f"{self.name} could not be reached") from exc
        if reply.status_code in (401, 403):
            raise FeedError(f"{self.name} refused the key. Check it under Settings.")
        if reply.status_code != 200:
            raise FeedError(f"{self.name} answered HTTP {reply.status_code}")
        try:
            items = reply.json()["items"]
        except (ValueError, KeyError, TypeError) as exc:
            raise FeedError(f"{self.name} sent something unexpected") from exc
        if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
            raise FeedError(f"{self.name} sent something unexpected")
        return items


def _rupees(value: Any) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, int):
        raise FeedError("An amount from the bank is not a whole number of paise")
    return Decimal(value).scaleb(-2)


def _line(key: str, item: dict[str, Any]) -> Line:
    """One transaction. A shape that is not known is refused, never guessed."""
    if not key or item.get("currency") != "INR" or not isinstance(item.get("created_at"), int):
        raise FeedError("A transaction from the bank has no id, date or known currency")
    came, gone = _rupees(item.get("credit")), _rupees(item.get("debit"))
    if (came > 0) == (gone > 0):
        raise FeedError("A transaction from the bank is neither money in nor money out")
    source = item.get("source") if isinstance(item.get("source"), dict) else {}
    notes = source.get("notes") if isinstance(source.get("notes"), dict) else {}
    words = [source.get("entity"), source.get("narration"), source.get("mode"),
             source.get("purpose"), source.get("reference_id"), *notes.values()]  # fmt: skip
    payer = source.get("payer_name")
    text = " ".join(str(w) for w in [*words, payer] if w and not isinstance(w, dict | list))
    reference = source.get("utr") or source.get("bank_reference")
    return Line(
        on=datetime.fromtimestamp(item["created_at"], UTC).astimezone(INDIA).date(),
        amount=came - gone,
        description=(text or "Transaction")[:2000],
        reference=str(reference)[:300] if reference else None,
        balance=_rupees(item["balance"]) if item.get("balance") is not None else None,
        key=key,
    )


def configured(settings: Settings) -> RazorpayX:
    key, secret, account = (
        settings.razorpayx_key_id, settings.razorpayx_key_secret, settings.razorpayx_account_number,
    )  # fmt: skip
    if not (key and secret and account):
        raise FeedNotConfiguredError("No bank connection. Add its details under Settings.")
    return RazorpayX(key, secret, account)
