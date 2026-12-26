"""Rules of the bank statements.

The statement is what the bank says. Lines are tied to payments and receipts
recorded elsewhere, by reference and amount. Money that arrived from an
investor, a grant or a customer is never recorded without a person.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.banking import matching, statements
from src.banking.matching import Record, Seen
from src.banking.models import BankAccount, BankImport, BankLine, BankRule, LineState, Meaning
from src.compliance.service import date_of, end_of, today
from src.config.constants import CommitmentStatus
from src.config.settings import Settings
from src.core.audit import apply_changes, record
from src.core.enums import ApprovalState
from src.core.identity import Principal
from src.core.models import ApprovalRequest
from src.core.work import notify_permission
from src.database.models import Commitment
from src.database.types import utcnow
from src.grants.applications import Applications
from src.grants.models import GrantApplication, GrantMilestone, GrantState
from src.investors.desk import InvestorDesk
from src.spending.models import Bill, BillPayment, BillState, CashBalance
from src.spending.service import BILL, TAX_OFFICE, ZERO, Spending, kept_back, paid
from src.tax.models import InvoiceReceipt, SalesInvoice, TdsDeposit
from src.tax.service import TaxDesk, unpaid_invoices

#: May do what the finance team allowed for an account, and nothing else.
MATCHER = Principal("bank statement matching", frozenset({"finance.read", "finance.write"}))
BALANCE_SOURCE = "Bank statements"
PAYMENT, GRANT, INVESTMENT, CUSTOMER, TDS = (
    "bill_payment", "grant_instalment", "investment", "customer_payment", "tds_deposit",
)  # fmt: skip


class BankError(ValueError):
    """A rule of the bank statements said no."""


def seen(line: BankLine) -> Seen:
    return Seen(line.id, line.on, line.amount, f"{line.description} {line.reference or ''}")


class Banking:
    def __init__(self, session: AsyncSession, by: Principal, settings: Settings):
        self.session = session
        self.by = by
        self.settings = settings

    def _log(self, item: Any, action: str, changes=None, reason=None) -> None:
        kind = {BankAccount: "bank_account", BankLine: "bank_line", BankRule: "bank_rule"}
        name = kind[type(item)]
        record(self.session, self.by, f"{name}.{action}", name, item.id, changes, reason)

    async def _saved(self, item: Any) -> Any:
        await self.session.flush()
        await self.session.refresh(item)
        return item

    # -- accounts --------------------------------------------------------------------

    async def account(self, account_id: int, *, lock: bool = False) -> BankAccount:
        query = select(BankAccount).where(BankAccount.id == account_id)
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        item = await self.session.scalar(query)
        if item is None:
            raise LookupError(f"No bank account {account_id}")
        return item

    async def _check(self, values: dict[str, Any], item: BankAccount | None = None) -> None:
        if name := values.get("name"):
            taken = await self.session.scalar(
                select(BankAccount.id).where(BankAccount.name == name)
            )
            if taken and (item is None or taken != item.id):
                raise BankError(f"There is already an account called {name}")
        fed = values.get("is_fed", item.is_fed if item else False)
        if fed and values.get("currency", item.currency if item else "INR") != "INR":
            raise BankError("The bank feed is for accounts in rupees")
        if values.get("is_fed"):
            other = await self.session.scalar(
                select(BankAccount.name).where(
                    BankAccount.is_fed.is_(True), BankAccount.id != (item.id if item else 0)
                )
            )
            if other:
                raise BankError(f"The bank feed is used for {other}. It serves one account.")

    async def add_account(self, values: dict[str, Any]) -> BankAccount:
        await self._check(values)
        item = BankAccount(**values)
        self.session.add(item)
        await self._saved(item)
        self._log(item, "added", {"name": {"to": item.name}})
        return item

    async def change_account(self, item: BankAccount, values: dict[str, Any]) -> BankAccount:
        await self._check(values, item)
        if values.get("currency", item.currency) != item.currency:
            raise BankError("The currency of an account does not change")
        if changes := apply_changes(item, values):
            self._log(item, "changed", changes)
        return await self._saved(item)

    # -- statements ------------------------------------------------------------------------

    async def import_file(
        self, item: BankAccount, *, filename: str, content: bytes, keep: bool
    ) -> dict[str, Any]:
        """Read a statement. Without ``keep`` nothing is stored, and it says what would be."""
        lines = statements.parse(filename, content)
        fed = await self.session.scalar(
            select(func.max(BankLine.on))
            .join(BankImport)
            .where(BankLine.account_id == item.id, BankImport.source == "feed")
        )
        if fed and lines[0].on <= fed:
            raise BankError(
                f"The bank feed already covers up to {fed}. Import only what is after that."
            )
        return await self.take(item, lines, source=filename, keep=keep)

    async def take(
        self, item: BankAccount, lines: list[statements.Line], *, source: str, keep: bool = True
    ) -> dict[str, Any]:
        item = await self.account(item.id, lock=True)
        prints = statements.fingerprints(lines)
        have = set(
            await self.session.scalars(
                select(BankLine.fingerprint).where(
                    BankLine.account_id == item.id, BankLine.on >= lines[0].on
                )
            )
        )
        new = [(line, p) for line, p in zip(lines, prints, strict=True) if p not in have]
        if lines[-1].on > today():
            raise BankError("The statement has dates in the future. Are day and month swapped?")
        last = await self._last(item)
        before = None
        # Only lines that follow on can be compared with the last balance.
        if new and last and last.balance is not None and new[0][0].on >= last.on:
            before = last.balance
        problem = statements.problem([line for line, _ in new], before) if new else None
        report = {
            "lines": len(lines),
            "added": len(new),
            "known": len(lines) - len(new),
            "first_on": lines[0].on,
            "last_on": lines[-1].on,
            "money_in": sum((n.amount for n, _ in new if n.amount > 0), ZERO),
            "money_out": -sum((n.amount for n, _ in new if n.amount < 0), ZERO),
            "balance": lines[-1].balance,
            "problem": problem,
            "sample": [
                {"on": n.on, "amount": n.amount, "description": n.description} for n, _ in new[:5]
            ],
        }
        if not keep:
            return report
        if new:
            entry = BankImport(
                account_id=item.id, source=source[:300], added=len(new),
                known=report["known"], first_on=lines[0].on, last_on=lines[-1].on,
                problem=problem, imported_by=self.by.name,
            )  # fmt: skip
            self.session.add(entry)
            await self.session.flush()
            for line, fingerprint in new:
                # One by one, so that ids keep the order of the statement.
                self.session.add(
                    BankLine(
                        account_id=item.id, import_id=entry.id, on=line.on, amount=line.amount,
                        balance=line.balance, description=line.description,
                        reference=line.reference, fingerprint=fingerprint,
                    )
                )  # fmt: skip
        item.covered_to = max(filter(None, [item.covered_to, lines[-1].on]))
        self._log(item, "statement_read", {"added": {"to": len(new)}, "source": {"to": source}})
        await self.session.flush()
        report |= await self.settle(item) if new else {}
        report["cash_recorded"] = await self.record_cash(item.currency)
        return report

    async def _last(self, item: BankAccount, on: date | None = None) -> BankLine | None:
        query = select(BankLine).where(BankLine.account_id == item.id)
        if on:
            query = query.where(BankLine.on <= on)
        return await self.session.scalar(
            query.order_by(BankLine.on.desc(), BankLine.id.desc()).limit(1)
        )

    async def record_cash(self, currency: str) -> str | None:
        """Keep the cash balance current, once every account's balance is known for a day."""
        accounts = list(
            await self.session.scalars(
                select(BankAccount).where(
                    BankAccount.currency == currency, BankAccount.is_active.is_(True)
                )
            )
        )
        if not accounts or any(a.covered_to is None for a in accounts):
            return None
        on = min(a.covered_to for a in accounts)
        lasts = [await self._last(a, on) for a in accounts]
        if any(line is None or line.balance is None for line in lasts):
            return None
        held = await self.session.scalar(
            select(CashBalance).where(CashBalance.on == on, CashBalance.currency == currency)
        )
        total = sum((line.balance for line in lasts), ZERO)
        # A figure a person typed may hold more than the bank, such as petty cash.
        if held and (held.source != BALANCE_SOURCE or held.amount == total):
            return None
        if total < 0:
            return None
        spending = Spending(self.session, self.by, self.settings)
        await spending.record_balance(
            on=on, currency=currency, amount=total, source=BALANCE_SOURCE
        )  # fmt: skip
        return str(total)

    # -- what the platform knows -------------------------------------------------------------------

    async def _taken(self) -> set[tuple[str, int]]:
        rows = await self.session.execute(
            select(BankLine.record_kind, BankLine.record_id).where(BankLine.record_id.is_not(None))
        )
        return {(kind, key) for kind, key in rows}

    async def recorded(self, currency: str, since: date) -> list[Record]:
        """Payments and receipts already recorded, that no bank line belongs to yet."""
        found: list[Record] = []
        rows = await self.session.execute(
            select(BillPayment, Bill)
            .join(Bill, Bill.id == BillPayment.bill_id)
            .where(
                Bill.currency == currency,
                BillPayment.undone_at.is_(None),
                BillPayment.paid_on >= since,
                func.coalesce(BillPayment.paid_to, "") != TAX_OFFICE,
            )
        )
        found += [
            Record(PAYMENT, p.id, -p.amount, f"Bill {b.number}, {b.vendor}",
                   f"#/spending/bills/{b.id}", p.paid_on, p.bank_reference, b.vendor)
            for p, b in rows.unique()
        ]  # fmt: skip
        rows = await self.session.execute(
            select(GrantMilestone, GrantApplication)
            .join(GrantApplication, GrantApplication.id == GrantMilestone.application_id)
            .where(GrantApplication.currency == currency, GrantMilestone.received_on >= since)
        )
        found += [
            Record(GRANT, m.id, m.received_amount, f"{a.programme}: {m.title}",
                   f"#/grants/applications/{a.id}", m.received_on, m.bank_reference or "",
                   a.programme)
            for m, a in rows.unique()
        ]  # fmt: skip
        found += [
            Record(INVESTMENT, c.id, c.amount, f"Investment of {c.investor_name}",
                   "#/fundraising", date_of(c.wired_at), c.bank_reference or "", c.investor_name)
            for c in await self.session.scalars(
                select(Commitment).where(
                    Commitment.status == CommitmentStatus.WIRED,
                    Commitment.currency == currency,
                    Commitment.wired_at > end_of(since - timedelta(days=1)),
                )
            )
        ]  # fmt: skip
        if currency == "INR":
            rows = await self.session.execute(
                select(InvoiceReceipt, SalesInvoice)
                .join(SalesInvoice, SalesInvoice.id == InvoiceReceipt.invoice_id)
                .where(InvoiceReceipt.received_on >= since, InvoiceReceipt.undone_at.is_(None))
            )
            found += [
                Record(CUSTOMER, r.id, r.amount, f"Invoice {i.number}, {i.customer}",
                       "#/tax/invoices", r.received_on, r.bank_reference, i.customer)
                for r, i in rows.unique()
            ]  # fmt: skip
            found += [
                Record(TDS, d.id, -(d.tax + d.extra), f"TDS of {d.period}, challan {d.challan}",
                       "#/tax/tds", d.paid_on, d.bank_reference or d.challan, "income tax")
                for d in await self.session.scalars(
                    select(TdsDeposit).where(
                        TdsDeposit.paid_on >= since, TdsDeposit.undone_at.is_(None)
                    )
                )
            ]  # fmt: skip
        taken = await self._taken()
        return [r for r in found if (r.kind, r.id) not in taken]

    async def bills_owed(self, currency: str) -> list[Record]:
        """What a payment for each approved bill would look like at the bank."""
        agreed = select(ApprovalRequest.subject_id).where(
            ApprovalRequest.action == BILL, ApprovalRequest.state == ApprovalState.APPROVED
        )
        rows = await self.session.scalars(
            select(Bill).where(
                Bill.currency == currency,
                or_(
                    Bill.state == BillState.APPROVED,
                    (Bill.state == BillState.RECORDED) & cast(Bill.id, String).in_(agreed),
                ),
            )
        )
        found = []
        for b in list(rows.unique()):
            owed = b.amount - paid(b) - await kept_back(self.session, b)
            if owed > 0:
                found.append(Record("bill", b.id, -owed, f"Pay bill {b.number}, {b.vendor}",
                                    f"#/spending/bills/{b.id}", None, b.number, b.vendor))  # fmt: skip
        return found

    async def expected(self, currency: str) -> list[Record]:
        """Money that is due and not recorded as received."""
        rows = await self.session.execute(
            select(GrantMilestone, GrantApplication)
            .join(GrantApplication, GrantApplication.id == GrantMilestone.application_id)
            .where(
                GrantApplication.state == GrantState.AWARDED,
                GrantApplication.currency == currency,
                GrantMilestone.received_on.is_(None),
                GrantMilestone.amount > 0,
            )
        )
        found = [
            Record("grant_milestone", m.id, m.amount, f"{a.programme}: {m.title}",
                   f"#/grants/applications/{a.id}", None, "", a.programme)
            for m, a in rows.unique()
        ]  # fmt: skip
        found += [
            Record("commitment", c.id, c.amount, f"Investment of {c.investor_name}",
                   "#/fundraising", None, "", c.investor_name)
            for c in await self.session.scalars(
                select(Commitment).where(
                    Commitment.status == CommitmentStatus.SIGNED, Commitment.currency == currency
                )
            )
        ]  # fmt: skip
        if currency == "INR":
            found += [
                Record("sales_invoice", i.id, i.left, f"Invoice {i.number}, {i.customer}",
                       "#/tax/invoices", None, i.number, i.customer)
                for i in await unpaid_invoices(self.session)
            ]  # fmt: skip
        return found

    # -- matching ------------------------------------------------------------------------------------

    def _match(self, line: BankLine, kind: str, key: int) -> None:
        line.state, line.record_kind, line.record_id = LineState.MATCHED, kind, key
        line.settled_by, line.settled_at = self.by.name, utcnow()

    async def _open_lines(self, item: BankAccount) -> list[BankLine]:
        return list(
            await self.session.scalars(
                select(BankLine)
                .where(BankLine.account_id == item.id, BankLine.state == LineState.OPEN)
                .order_by(BankLine.on, BankLine.id)
                .with_for_update(of=BankLine)
            )
        )

    async def settle(self, item: BankAccount) -> dict[str, int]:
        """Tie open lines to records wherever there is no doubt."""
        counts = {"matched": 0, "paid": 0, "explained": 0}
        lines = await self._open_lines(item)
        if not lines:
            return counts | {"open": 0}
        by_id = {line.id: line for line in lines}
        since = lines[0].on - timedelta(days=31)
        records = await self.recorded(item.currency, since)
        for line, r in matching.pair([seen(line) for line in lines], records):
            self._match(by_id.pop(line.id), r.kind, r.id)
            counts["matched"] += 1
        if item.records_payments and by_id:
            counts["paid"] = await self._pay_what_left(item, by_id)
        rules = list(
            await self.session.scalars(
                select(BankRule).where(BankRule.is_active.is_(True)).order_by(BankRule.id)
            )
        )
        for line in by_id.values():
            if rule := next((r for r in rules if _applies(r, line)), None):
                line.state, line.meaning, line.note = LineState.EXPLAINED, rule.meaning, rule.note
                line.settled_by, line.settled_at = f"rule {rule.id}", utcnow()
                counts["explained"] += 1
        await self.session.flush()
        counts["open"] = len(by_id) - counts["explained"]
        return counts

    async def _pay_what_left(self, item: BankAccount, by_id: dict[int, BankLine]) -> int:
        """Record approved bills as paid, where one line can only be one of them."""
        spending = Spending(self.session, self.by, self.settings)
        count = 0
        owed = await self.bills_owed(item.currency)
        for line, r in matching.pair([seen(line) for line in by_id.values()], owed):
            if not matching.has_name(line, r):
                continue
            await self._record_payment(spending, by_id.pop(line.id), r.id)
            count += 1
        return count

    async def _record_payment(self, spending: Spending, line: BankLine, bill_id: int) -> None:
        bill = await spending.bill(bill_id, lock=True)
        await spending.pay(
            bill,
            amount=-line.amount,
            paid_on=line.on,
            bank_reference=(line.reference or f"Bank line {line.id}"),
            paid_to=None,
        )
        payment = max((p for p in bill.payments if p.undone_at is None), key=lambda p: p.id)
        self._match(line, PAYMENT, payment.id)

    async def suggestions(self, lines: Iterable[BankLine]) -> dict[int, list[dict[str, Any]]]:
        """For each open line, what it could be. The likeliest comes first."""
        lines = [line for line in lines if line.state == LineState.OPEN]
        by_currency: dict[str, list[BankLine]] = defaultdict(list)
        for line in lines:
            by_currency[line.account.currency].append(line)
        found: dict[int, list[dict[str, Any]]] = {}
        for currency, group in by_currency.items():
            since = min(line.on for line in group) - timedelta(days=31)
            records = await self.recorded(currency, since)
            due = await self.bills_owed(currency) + await self.expected(currency)
            for line in group:
                s = seen(line)
                fitting = [r for r in records + due if matching.fits(s, r)]
                fitting.sort(key=lambda r: (not matching.certain(s, r), r.on is None))
                found[line.id] = [
                    {"kind": r.kind, "id": r.id, "label": r.label, "link": r.link,
                     "recorded": r.on is not None, "likely": matching.certain(s, r)}
                    for r in fitting[:5]
                ]  # fmt: skip
        return found

    # -- what a person says about a line -----------------------------------------------------------------

    async def line(self, line_id: int) -> BankLine:
        item = await self.session.scalar(
            select(BankLine)
            .where(BankLine.id == line_id)
            .with_for_update(of=BankLine)
            .execution_options(populate_existing=True)
        )
        if item is None:
            raise LookupError(f"No bank line {line_id}")
        return item

    async def match(self, line: BankLine, kind: str, key: int) -> BankLine:
        """Tie a line to one of its suggestions, recording the money if it is not yet."""
        if line.state != LineState.OPEN:
            raise BankError("Something is already said about this line")
        options = (await self.suggestions([line]))[line.id]
        if not any(o["kind"] == kind and o["id"] == key for o in options):
            raise BankError("That does not fit this line")
        reference = line.reference or f"Bank line {line.id}"
        if kind == "bill":
            await self._record_payment(
                Spending(self.session, self.by, self.settings), line, key
            )  # fmt: skip
        elif kind == "grant_milestone":
            self.by.require("fundraising.write")
            milestone = await self.session.get(GrantMilestone, key)
            grants = Applications(self.session, self.by, self.settings)
            await grants.receive(
                await grants.get(milestone.application_id), key,
                amount=line.amount, received_on=line.on, bank_reference=reference,
            )  # fmt: skip
            self._match(line, GRANT, key)
        elif kind == "commitment":
            self.by.require("fundraising.write")
            commitment = await self.session.get(Commitment, key, with_for_update=True)
            await InvestorDesk(self.session, self.by, self.settings).move_commitment(
                commitment, CommitmentStatus.WIRED, evidence=reference
            )
            self._match(line, INVESTMENT, key)
        elif kind == "sales_invoice":
            desk = TaxDesk(self.session, self.by, self.settings)
            receipt = await desk.receive(
                await self.session.get(SalesInvoice, key), amount=line.amount, withheld=Decimal(0),
                received_on=line.on, bank_reference=reference,
            )  # fmt: skip
            self._match(line, CUSTOMER, receipt.id)
        else:
            self._match(line, kind, key)
        self._log(line, "matched", {"record": {"to": f"{line.record_kind} {line.record_id}"}})
        return await self._saved(line)

    async def explain(self, line: BankLine, meaning: Meaning, note: str | None) -> BankLine:
        if line.state == LineState.MATCHED:
            raise BankError("This line belongs to a record. Open it again first.")
        line.state, line.meaning, line.note = LineState.EXPLAINED, meaning, note
        line.settled_by, line.settled_at = self.by.name, utcnow()
        self._log(line, "explained", {"meaning": {"to": meaning}}, note)
        return await self._saved(line)

    async def reopen(self, line: BankLine, reason: str) -> BankLine:
        """Take back what was said. The payment or receipt itself stays recorded."""
        if line.state == LineState.OPEN:
            raise BankError("Nothing is said about this line yet")
        before = line.meaning or f"{line.record_kind} {line.record_id}"
        line.state, line.record_kind, line.record_id = LineState.OPEN, None, None
        line.meaning = line.note = line.settled_by = line.settled_at = None
        self._log(line, "opened_again", {"was": {"from": str(before)}}, reason)
        return await self._saved(line)

    # -- rules -----------------------------------------------------------------------------------------------

    async def add_rule(self, values: dict[str, Any]) -> tuple[BankRule, int]:
        """A rule explains lines from now on, and the open ones there are."""
        if len(matching.squash(values["contains"])) < 4:
            raise BankError("Use at least four letters or digits, or it fits too much")
        direction = values.get("direction")
        same = await self.session.scalar(
            select(BankRule).where(
                func.lower(BankRule.contains) == values["contains"].lower(),
                BankRule.direction == direction if direction else BankRule.direction.is_(None),
            )
        )
        if same:
            raise BankError(f"Rule {same.id} already does this")
        item = BankRule(created_by=self.by.name, **values)
        self.session.add(item)
        await self._saved(item)
        self._log(item, "added", {"contains": {"to": item.contains}})
        count = 0
        for account in await self.session.scalars(select(BankAccount)):
            count += (await self.settle(account))["explained"]
        return item, count

    async def switch_rule(self, item: BankRule, is_active: bool) -> BankRule:
        if changes := apply_changes(item, {"is_active": is_active}):
            self._log(item, "changed", changes)
        return await self._saved(item)


def _applies(rule: BankRule, line: BankLine) -> bool:
    if rule.direction and rule.direction != ("in" if line.amount > 0 else "out"):
        return False
    text = matching.squash(f"{line.description} {line.reference or ''}")
    return matching.squash(rule.contains) in text


async def waiting(session: AsyncSession, before: date | None = None) -> tuple[int, Decimal]:
    """Lines nobody explained yet, and how much money they moved."""
    query = select(func.count(), func.coalesce(func.sum(func.abs(BankLine.amount)), 0)).where(
        BankLine.state == LineState.OPEN
    )
    if before:
        query = query.where(BankLine.on <= before)
    count, amount = (await session.execute(query)).one()
    return count, Decimal(amount)


async def run(session: AsyncSession, settings: Settings, feed: Any | None) -> dict[str, Any]:
    """The scheduled step: read the feed, match again, and say what is left."""
    banking = Banking(session, MATCHER, settings)
    counts: dict[str, Any] = {"added": 0, "matched": 0, "paid": 0, "explained": 0}
    for item in list(
        await session.scalars(select(BankAccount).where(BankAccount.is_active.is_(True)))
    ):
        if item.is_fed and feed is not None:
            on = today()
            # Two days again: a line can be posted late.
            since = (item.covered_to or on - timedelta(days=30)) - timedelta(days=2)
            filed = await session.scalar(
                select(func.max(BankLine.on))
                .join(BankImport)
                .where(BankLine.account_id == item.id, BankImport.source != "feed")
            )
            if filed:
                since = max(since, filed + timedelta(days=1))
            if since <= on and (lines := await feed.lines(since, on)):
                counts["added"] += (await banking.take(item, lines, source="feed"))["added"]
            item.covered_to, item.fed_at = max(on, item.covered_to or on), utcnow()
            await banking.record_cash(item.currency)
        for key, value in (await banking.settle(item)).items():
            if key in counts:
                counts[key] += value
        await session.commit()
    count, _ = await waiting(session, today() - timedelta(days=3))
    counts["waiting"] = count
    if count:
        await notify_permission(
            session,
            "finance.write",
            kind="bank",
            message=f"{count} bank line{'s' if count > 1 else ''} not explained yet",
            link="#/banking",
            dedupe_key=f"bank:open:{today():%G-%V}",
        )
    return counts
