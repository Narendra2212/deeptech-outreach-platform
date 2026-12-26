"""Rules of spending.

Money is planned in a budget, asked for as a purchase, committed when a person
places the order, owed when the bill comes and gone when it is paid. Each step
is recorded by a person. The platform orders nothing and pays nobody.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from collections.abc import Iterable
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.banking.models import BankLine, LineState
from src.compliance.service import end_of, today
from src.config.constants import CommitmentStatus
from src.config.settings import Settings
from src.core.approvals import ApprovalService
from src.core.audit import apply_changes, record
from src.core.enums import ApprovalState
from src.core.identity import Principal
from src.core.models import ApprovalRequest
from src.crm.directory import safe_cell
from src.database.models import Commitment
from src.database.types import utcnow
from src.grants.applications import Applications, GrantError
from src.grants.models import (
    GrantApplication,
    GrantBudgetLine,
    GrantExpense,
    GrantMilestone,
    GrantState,
)
from src.projects.models import Milestone, Project, ProjectState
from src.projects.service import OPEN as OPEN_MILESTONES
from src.spending.models import (
    Bill,
    BillFile,
    BillPayment,
    BillState,
    Budget,
    BudgetLine,
    BudgetState,
    CashBalance,
    Purchase,
    PurchaseLine,
    PurchaseState,
    RecurringCost,
)
from src.spending.outlook import Cost, Monthly, look_ahead, month_of, months_from
from src.tax.models import BillTax, Deduct, InvoiceReceipt

BUDGET = "spending.budget"
PURCHASE = "spending.purchase"
BILL = "spending.bill"
APPROVE = "spending.approve"
#: Who the TDS kept back from a vendor is paid to.
TAX_OFFICE = "Income-tax Department"

ZERO = Decimal(0)
CENT = Decimal("0.01")
COMMITTED = (PurchaseState.ORDERED, PurchaseState.RECEIVED)
#: A bank balance older than this is pointed out.
STALE_BALANCE = timedelta(days=35)


class SpendingError(ValueError):
    """A spending rule said no. The message is shown to the user."""


def vendor_key(name: str) -> str:
    """The same company however it was typed: "ABC Pvt. Ltd" and "abc pvt ltd"."""
    key = re.sub(r"[^\w]+", " ", name.casefold()).strip()
    if not key:
        raise SpendingError("Give the vendor's name")
    return key[:300]


def bill_number(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().upper()


def paid(bill: Bill) -> Decimal:
    return sum((p.amount for p in bill.payments if p.undone_at is None), ZERO)


def _money(currency: str, amount: Decimal) -> str:
    return f"{currency} {amount:,.2f}"


async def kept_back(session: AsyncSession, item: Bill) -> Decimal:
    """TDS on this bill that the tax office has not been paid yet."""
    tax = await session.get(BillTax, item.id)
    if tax is None or not tax.is_confirmed or tax.tds != Deduct.DEDUCT or tax.deposit_id:
        return ZERO
    return tax.tds_amount if item.currency == "INR" else ZERO


async def free_line(session: AsyncSession, kind: str, record_id: int) -> None:
    """The record is gone, so the bank line it explained is open again."""
    await session.execute(
        update(BankLine)
        .where(BankLine.record_kind == kind, BankLine.record_id == record_id)
        .values(state=LineState.OPEN, record_kind=None, record_id=None, settled_by=None,
                settled_at=None)
    )  # fmt: skip


# -- what was spent on what ------------------------------------------------------


async def usage(session: AsyncSession, column: str) -> dict[int, dict[str, Decimal]]:
    """Committed, billed and paid for each budget line, grant line or milestone.

    An order counts as committed only for the part not billed yet, so nothing
    is counted twice as it moves from order to bill to payment.
    """
    billed = (
        select(Bill.purchase_id, func.sum(Bill.amount).label("amount"))
        .where(Bill.state != BillState.VOID)
        .group_by(Bill.purchase_id)
        .subquery()
    )
    waiting = func.greatest(Purchase.total - func.coalesce(billed.c.amount, 0), 0)
    of_order, of_bill = getattr(Purchase, column), getattr(Bill, column)
    queries = {
        "committed": select(of_order, func.sum(waiting))
        .outerjoin(billed, billed.c.purchase_id == Purchase.id)
        .where(Purchase.state.in_(COMMITTED), of_order.is_not(None))
        .group_by(of_order),
        "billed": select(of_bill, func.sum(Bill.amount))
        .where(Bill.state != BillState.VOID, of_bill.is_not(None))
        .group_by(of_bill),
        "paid": select(of_bill, func.sum(BillPayment.amount))
        .join(BillPayment, BillPayment.bill_id == Bill.id)
        .where(Bill.state != BillState.VOID, BillPayment.undone_at.is_(None), of_bill.is_not(None))
        .group_by(of_bill),
    }
    found: dict[int, dict[str, Decimal]] = {}
    for name, query in queries.items():
        for key, amount in await session.execute(query):
            found.setdefault(key, {"committed": ZERO, "billed": ZERO, "paid": ZERO})
            found[key][name] = Decimal(amount).quantize(CENT)
    return found


NOTHING = {"committed": ZERO, "billed": ZERO, "paid": ZERO}


async def grant_use(session: AsyncSession, line_id: int | None = None) -> dict[int, Decimal]:
    """What is gone or promised from each grant line.

    Spending already charged to the grant is on the grant's own record, whether
    it came from a bill here or was entered there.
    """
    charged = select(GrantExpense.budget_line_id, func.sum(GrantExpense.amount)).group_by(
        GrantExpense.budget_line_id
    )
    waiting = (
        select(Bill.grant_line_id, func.sum(Bill.amount))
        .where(
            Bill.state != BillState.VOID,
            Bill.grant_line_id.is_not(None),
            Bill.grant_expense_id.is_(None),
        )
        .group_by(Bill.grant_line_id)
    )
    if line_id:
        charged = charged.where(GrantExpense.budget_line_id == line_id)
        waiting = waiting.where(Bill.grant_line_id == line_id)
    total: dict[int, Decimal] = {}
    for query in (charged, waiting):
        for key, amount in await session.execute(query):
            total[key] = total.get(key, ZERO) + amount
    for key, use in (await usage(session, "grant_line_id")).items():
        total[key] = total.get(key, ZERO) + use["committed"]
    return total


def seen_by(by: Principal, model: type[Purchase] | type[Bill]) -> list[Any]:
    """Conditions that keep salaries and other private spending to finance."""
    if by.can("finance.read"):
        return []
    private = (
        select(BudgetLine.id).join(Budget).where(Budget.confidential.is_(True)).scalar_subquery()
    )
    rules = [or_(model.budget_line_id.is_(None), model.budget_line_id.not_in(private))]
    if model is Bill:
        rules.append(Bill.recurring_id.is_(None))
    return rules


class Spending:
    def __init__(self, session: AsyncSession, by: Principal, settings: Settings):
        self.session = session
        self.by = by
        self.settings = settings
        self.approvals = ApprovalService(session)

    def _log(
        self,
        kind: str,
        item: Any,
        action: str,
        changes: dict | None = None,
        reason: str | None = None,
    ) -> None:
        record(self.session, self.by, f"{kind}.{action}", kind, item.id, changes, reason)

    async def _saved(self, item: Any) -> Any:
        await self.session.flush()
        await self.session.refresh(item)
        return item

    async def _withdraw(self, action: str, kind: str, item: Any) -> None:
        await self.approvals.withdraw(action=action, subject_type=kind, subject_id=item.id)

    # -- budgets -------------------------------------------------------------------

    async def budget(self, budget_id: int) -> Budget:
        item = await self.session.get(Budget, budget_id)
        if item is None or (item.confidential and not self.by.can("finance.read")):
            raise LookupError(f"No budget {budget_id}")
        return item

    async def _check_budget(self, values: dict[str, Any], item: Budget | None = None) -> None:
        now = item.confidential if item else False
        if values.get("confidential", now) != now:
            self.by.require("finance.write")
        start = values.get("starts_on", item.starts_on if item else None)
        end = values.get("ends_on", item.ends_on if item else None)
        if start and end and end < start:
            raise SpendingError("The budget cannot end before it starts")
        if name := values.get("name"):
            taken = await self.session.scalar(select(Budget.id).where(Budget.name == name))
            if taken and (item is None or taken != item.id):
                raise SpendingError(f"There is already a budget called {name}")

    async def add_budget(
        self, values: dict[str, Any], lines: list[tuple[str, Decimal]], reason: str | None = None
    ) -> Budget:
        """Write a budget and ask for its approval. Until then nothing can use it."""
        await self._check_budget(values)
        if project_id := values.get("project_id"):
            project = await self.session.get(Project, project_id)
            if project is None:
                raise LookupError(f"No project {project_id}")
            if values.setdefault("currency", project.currency) != project.currency:
                raise SpendingError(f"The project is kept in {project.currency}")
        item = Budget(created_by=self.by.name, lines=[], **values)
        self.session.add(item)
        await self._saved(item)
        self._log("budget", item, "added", {"name": {"to": item.name}})
        await self.propose(item, lines, reason)
        return item

    async def change_budget(self, item: Budget, values: dict[str, Any]) -> Budget:
        """Names and dates. Amounts change only through a proposal."""
        if item.state == BudgetState.CLOSED:
            raise SpendingError("This budget is closed")
        await self._check_budget(values, item)
        if values.get("confidential") and await self._on_milestones(item):
            raise SpendingError("Spending from this budget is shown on milestones already")
        if changes := apply_changes(item, values):
            self._log("budget", item, "changed", changes)
        return await self._saved(item)

    async def _on_milestones(self, item: Budget) -> bool:
        lines = [line.id for line in item.lines]
        for model in (Purchase, Bill):
            if await self.session.scalar(
                select(model.id)
                .where(model.budget_line_id.in_(lines), model.milestone_id.is_not(None))
                .limit(1)
            ):
                return True
        return False

    async def _check_lines(self, item: Budget, lines: list[tuple[str, Decimal]]) -> None:
        names = [name.casefold() for name, _ in lines]
        if not lines:
            raise SpendingError("Give at least one category")
        if len(set(names)) < len(names):
            raise SpendingError("Each category can appear once")
        wanted = {name.casefold(): amount for name, amount in lines}
        used = await usage(self.session, "budget_line_id")
        for line in item.lines:
            use = used.get(line.id, NOTHING)
            gone = use["committed"] + use["billed"]
            if wanted.get(line.category.casefold(), ZERO) < gone:
                raise SpendingError(
                    f"{_money(item.currency, gone)} is already spent or ordered for {line.category}"
                )

    def _budget_content(self, item: Budget) -> dict[str, Any]:
        return {
            "name": item.name,
            "project": item.project_id,
            "currency": item.currency,
            "lines": item.proposal,
        }

    async def propose(
        self, item: Budget, lines: list[tuple[str, Decimal]], reason: str | None = None
    ) -> ApprovalRequest:
        """Ask for new amounts. The agreed ones stay in force until then."""
        if item.state == BudgetState.CLOSED:
            raise SpendingError("This budget is closed")
        if item.state == BudgetState.ACTIVE and not reason:
            raise SpendingError("Say why the budget should change")
        await self._check_lines(item, lines)
        item.proposal = [[name.strip(), str(amount.quantize(CENT))] for name, amount in lines]
        item.proposal_reason = reason
        total = sum((amount for _, amount in lines), ZERO)
        before = sum((line.amount for line in item.lines), ZERO)
        was = f", now {_money(item.currency, before)}" if item.lines else ""
        request = await self.approvals.request(
            action=BUDGET,
            permission=APPROVE,
            subject_type="budget",
            subject_id=item.id,
            content=self._budget_content(item),
            summary=f"Budget “{item.name}”: {_money(item.currency, total)}{was}"
            + (f". {reason}" if reason else ""),
            by=self.by,
            amount=total,
            currency=item.currency,
        )
        self._log("budget", item, "proposed", {"lines": {"to": item.proposal}}, reason)
        await self._saved(item)
        return request

    async def drop_proposal(self, item: Budget) -> Budget:
        if item.proposal is None:
            raise SpendingError("Nothing is proposed")
        await self._withdraw(BUDGET, "budget", item)
        item.proposal = item.proposal_reason = None
        self._log("budget", item, "proposal_dropped")
        return await self._saved(item)

    async def apply_proposal(self, item: Budget) -> Budget:
        """Put approved amounts into force."""
        if item.proposal is None:
            raise SpendingError("Nothing is proposed")
        await self.session.scalars(
            select(BudgetLine).where(BudgetLine.budget_id == item.id).with_for_update(of=BudgetLine)
        )
        lines = [(name, Decimal(amount)) for name, amount in item.proposal]
        await self._check_lines(item, lines)
        await self.approvals.consume(
            action=BUDGET,
            subject_type="budget",
            subject_id=item.id,
            content=self._budget_content(item),
        )
        before = {line.category: line.amount for line in item.lines}
        held = {line.category.casefold(): line for line in item.lines}
        for name, amount in lines:
            if line := held.pop(name.casefold(), None):
                line.category, line.amount = name, amount
            else:
                self.session.add(BudgetLine(budget_id=item.id, category=name, amount=amount))
        for line in held.values():
            # Kept at nothing if an old purchase still names it.
            line.amount = ZERO
            if not await self._named(line.id):
                await self.session.delete(line)
        item.state = BudgetState.ACTIVE
        reason, item.proposal, item.proposal_reason = item.proposal_reason, None, None
        self._log("budget", item, "in_force", {"lines": {"from": before, "to": lines}}, reason)
        return await self._saved(item)

    async def _named(self, line_id: int) -> bool:
        for model in (Purchase, Bill):
            if await self.session.scalar(
                select(model.id).where(model.budget_line_id == line_id).limit(1)
            ):
                return True
        return False

    async def close_budget(self, item: Budget, reason: str) -> Budget:
        used = await usage(self.session, "budget_line_id")
        if any(used.get(line.id, NOTHING)["committed"] for line in item.lines):
            raise SpendingError("Orders against it are still open")
        await self._withdraw(BUDGET, "budget", item)
        item.state, item.proposal, item.proposal_reason = BudgetState.CLOSED, None, None
        self._log("budget", item, "closed", None, reason)
        return await self._saved(item)

    # -- what money is spent on --------------------------------------------------------

    async def _check_charge(self, values: dict[str, Any], currency: str) -> None:
        """The budget, grant and milestone named must exist, be open and fit together."""
        line = grant_line = milestone = None
        if line_id := values.get("budget_line_id"):
            line = await self.session.get(BudgetLine, line_id)
            if line is None or (line.budget.confidential and not self.by.can("finance.read")):
                raise SpendingError("Choose a budget category that exists")
            if line.budget.state != BudgetState.ACTIVE:
                raise SpendingError(f"The budget “{line.budget.name}” is not in force")
            if line.budget.currency != currency:
                raise SpendingError(f"That budget is kept in {line.budget.currency}")
        if line_id := values.get("grant_line_id"):
            grant_line = await self.session.get(GrantBudgetLine, line_id)
            grant = grant_line and await self.session.get(
                GrantApplication, grant_line.application_id
            )
            if grant is None:
                raise SpendingError("Choose a grant category that exists")
            if grant.state != GrantState.AWARDED:
                raise SpendingError("Only an awarded grant can pay for something")
            if grant.currency != currency:
                raise SpendingError(f"That grant is kept in {grant.currency}")
        if milestone_id := values.get("milestone_id"):
            milestone = await self.session.get(Milestone, milestone_id)
            if milestone is None:
                raise SpendingError("Choose a milestone that exists")
            if milestone.project.currency != currency:
                raise SpendingError(f"That project is kept in {milestone.project.currency}")
            if line and line.budget.project_id not in (None, milestone.project_id):
                raise SpendingError("The budget and the milestone belong to different projects")
            if (line and line.budget.confidential) or values.get("recurring_id"):
                raise SpendingError(
                    "The project team sees what a milestone cost, so confidential or monthly "
                    "costs cannot be put on one"
                )

    async def _check_room(self, item: Purchase, *, lock: bool = False) -> None:
        """Refuse an order that the agreed budget or the grant cannot carry."""

        async def held(model: Any, line_id: int) -> Any:
            query = select(model).where(model.id == line_id)
            # Two orders at once could otherwise both take the last of it.
            return await self.session.scalar(query.with_for_update(of=model) if lock else query)

        if item.budget_line_id is None and item.grant_line_id is None:
            raise SpendingError("Choose the budget or grant that pays for it")
        if item.budget_line_id:
            line = await held(BudgetLine, item.budget_line_id)
            use = (await usage(self.session, "budget_line_id")).get(line.id, NOTHING)
            left = line.amount - use["committed"] - use["billed"]
            if item.total > left:
                raise SpendingError(
                    f"{line.category} in “{line.budget.name}” has {_money(item.currency, left)} "
                    "left. Propose a change to the budget first."
                )
        if item.grant_line_id:
            line = await held(GrantBudgetLine, item.grant_line_id)
            gone = (await grant_use(self.session, line.id)).get(line.id, ZERO)
            if item.total > line.amount - gone:
                raise SpendingError(
                    f"{line.category} on the grant has "
                    f"{_money(item.currency, line.amount - gone)} left. Agree a change with the "
                    "funder first."
                )

    # -- purchases ---------------------------------------------------------------------

    async def purchase(self, purchase_id: int, *, lock: bool = False) -> Purchase:
        query = select(Purchase).where(Purchase.id == purchase_id, *seen_by(self.by, Purchase))
        if lock:
            query = query.with_for_update(of=Purchase).execution_options(populate_existing=True)
        item = await self.session.scalar(query)
        if item is None:
            raise LookupError(f"No purchase {purchase_id}")
        return item

    def _price(self, item: Purchase, lines: list[dict[str, Any]] | None) -> None:
        if lines is not None:
            item.lines = [PurchaseLine(**line) for line in lines]
        if not item.lines:
            raise SpendingError("List what is to be bought")
        goods = sum(((line.quantity * line.unit_price).quantize(CENT) for line in item.lines), ZERO)
        item.total = goods + (item.extra_charges or ZERO)
        if item.total <= 0:
            raise SpendingError("The total must be more than nothing")

    async def add_purchase(self, values: dict[str, Any], lines: list[dict[str, Any]]) -> Purchase:
        await self._check_charge(values, values["currency"])
        item = Purchase(
            requested_by=self.by.name, vendor_key=vendor_key(values["vendor"]), lines=[], **values
        )
        self._price(item, lines)
        self.session.add(item)
        await self._saved(item)
        self._log("purchase", item, "added", {"title": {"to": item.title},
                                              "total": {"to": item.total}})  # fmt: skip
        return item

    async def change_purchase(
        self, item: Purchase, values: dict[str, Any], lines: list[dict[str, Any]] | None = None
    ) -> Purchase:
        if item.state != PurchaseState.DRAFT:
            raise SpendingError("Only a draft can be changed. Take it back first.")
        charged = ("budget_line_id", "grant_line_id", "milestone_id")
        await self._check_charge(
            {k: values.get(k, getattr(item, k)) for k in charged},
            values.get("currency", item.currency),
        )
        if "vendor" in values:
            values = {**values, "vendor_key": vendor_key(values["vendor"])}
        before = item.total
        changes = apply_changes(item, values)
        self._price(item, lines)
        if item.total != before:
            changes["total"] = {"from": before, "to": item.total}
        if changes or lines is not None:
            self._log("purchase", item, "changed", changes)
        return await self._saved(item)

    def _purchase_content(self, item: Purchase) -> dict[str, Any]:
        fields = ("title", "reason", "vendor", "currency", "extra_charges", "total",
                  "budget_line_id", "grant_line_id", "milestone_id")  # fmt: skip
        return {f: getattr(item, f) for f in fields} | {
            "lines": [
                # As stored, so that "2" and "2.000" are the same order.
                [x.description, f"{x.quantity:.3f}", f"{x.unit_price:.2f}"]
                for x in item.lines
            ]
        }

    async def request_purchase(self, item: Purchase) -> ApprovalRequest:
        if item.state != PurchaseState.DRAFT:
            raise SpendingError("This has been sent for approval already")
        charged = {k: getattr(item, k) for k in ("budget_line_id", "grant_line_id", "milestone_id")}
        await self._check_charge(charged, item.currency)
        await self._check_room(item)
        item.state = PurchaseState.PENDING_APPROVAL
        request = await self.approvals.request(
            action=PURCHASE,
            permission=APPROVE,
            subject_type="purchase",
            subject_id=item.id,
            content=self._purchase_content(item),
            summary=f"Buy “{item.title}” from {item.vendor} for "
            f"{_money(item.currency, item.total)}. {item.reason}"[:1000],
            by=self.by,
            amount=item.total,
            currency=item.currency,
        )
        self._log("purchase", item, "submitted")
        await self._saved(item)
        return request

    async def take_back(self, item: Purchase) -> Purchase:
        if item.state != PurchaseState.PENDING_APPROVAL:
            raise SpendingError("It is not waiting for approval")
        await self._withdraw(PURCHASE, "purchase", item)
        item.state = PurchaseState.DRAFT
        self._log("purchase", item, "taken_back")
        return await self._saved(item)

    async def ordered(self, item: Purchase, *, ordered_on: date, reference: str) -> Purchase:
        """Record that a person placed the approved order. The platform never orders."""
        if item.state != PurchaseState.PENDING_APPROVAL:
            raise SpendingError("Ask for approval first")
        self._not_future(ordered_on)
        await self._check_room(item, lock=True)
        await self.approvals.consume(
            action=PURCHASE,
            subject_type="purchase",
            subject_id=item.id,
            content=self._purchase_content(item),
        )
        item.state, item.ordered_on = PurchaseState.ORDERED, ordered_on
        item.ordered_by, item.order_reference = self.by.name, reference
        self._log("purchase", item, "ordered", {"reference": {"to": reference}})
        return await self._saved(item)

    async def received(self, item: Purchase, *, received_on: date, note: str) -> Purchase:
        if item.state != PurchaseState.ORDERED:
            raise SpendingError("Only something on order can be received")
        self._not_future(received_on)
        item.state, item.received_on, item.received_note = (
            PurchaseState.RECEIVED,
            received_on,
            note,
        )
        self._log("purchase", item, "received", {"on": {"to": received_on}}, note)
        return await self._saved(item)

    async def end_purchase(self, item: Purchase, reason: str) -> Purchase:
        """Release what is still set aside. With bills it is closed, without it is cancelled."""
        if item.state in (PurchaseState.CLOSED, PurchaseState.CANCELLED):
            raise SpendingError(f"This purchase is {item.state.value}")
        billed = await self._billed(item)
        if item.state == PurchaseState.RECEIVED and not billed:
            raise SpendingError("It has arrived. Record its bill first.")
        await self._withdraw(PURCHASE, "purchase", item)
        item.state = PurchaseState.CLOSED if billed else PurchaseState.CANCELLED
        item.closed_reason = reason
        self._log("purchase", item, item.state.value, None, reason)
        return await self._saved(item)

    async def _billed(self, item: Purchase, *, without: int | None = None) -> Decimal:
        query = select(func.coalesce(func.sum(Bill.amount), 0)).where(
            Bill.purchase_id == item.id, Bill.state != BillState.VOID
        )
        if without:
            query = query.where(Bill.id != without)
        return Decimal(await self.session.scalar(query))

    @staticmethod
    def _not_future(day: date) -> None:
        if day > today():
            raise SpendingError("That date is in the future")

    # -- bills ---------------------------------------------------------------------------

    async def bill(self, bill_id: int, *, lock: bool = False) -> Bill:
        query = select(Bill).where(Bill.id == bill_id, *seen_by(self.by, Bill))
        if lock:
            query = query.with_for_update(of=Bill).execution_options(populate_existing=True)
        item = await self.session.scalar(query)
        if item is None:
            raise LookupError(f"No bill {bill_id}")
        return item

    async def _prepare_bill(self, values: dict[str, Any], item: Bill | None = None) -> dict:
        """Complete the values from the purchase or monthly cost, and check them."""

        def now(name: str) -> Any:
            return values.get(name, getattr(item, name) if item else None)

        values = dict(values)
        if "number" in values:
            values["number"] = bill_number(values["number"])
        if "vendor" in values:
            values["vendor_key"] = vendor_key(values["vendor"])
        self._not_future(now("billed_on"))
        if now("due_on") and now("due_on") < now("billed_on"):
            raise SpendingError("A bill cannot be due before its own date")
        if now("tax") and now("tax") > now("amount"):
            raise SpendingError("The tax cannot be more than the bill")
        if now("purchase_id") and now("recurring_id"):
            raise SpendingError("A bill belongs to a purchase or to a monthly cost, not both")
        if purchase_id := now("purchase_id"):
            purchase = await self.purchase(purchase_id)
            if purchase.state not in (*COMMITTED, PurchaseState.CLOSED):
                raise SpendingError("That purchase was not ordered")
            if purchase.vendor_key != now("vendor_key"):
                raise SpendingError(f"The purchase is from {purchase.vendor}")
            if purchase.currency != now("currency"):
                raise SpendingError(f"The purchase is in {purchase.currency}")
            # A bill is spent on what its order was approved for.
            for name in ("budget_line_id", "grant_line_id", "milestone_id"):
                values[name] = getattr(purchase, name)
        elif recurring_id := now("recurring_id"):
            self.by.require("finance.read")
            cost = await self.session.get(RecurringCost, recurring_id)
            if cost is None:
                raise SpendingError("Choose a monthly cost that exists")
            if cost.currency != now("currency"):
                raise SpendingError(f"That monthly cost is in {cost.currency}")
        if not now("purchase_id"):
            names = ("budget_line_id", "grant_line_id", "milestone_id", "recurring_id")
            await self._check_charge({n: now(n) for n in names}, now("currency"))
        same = await self.session.scalar(
            select(Bill.id).where(
                Bill.vendor_key == now("vendor_key"),
                Bill.number == now("number"),
                Bill.state != BillState.VOID,
                Bill.id != (item.id if item else 0),
            )
        )
        if same:
            raise SpendingError(f"This bill is already recorded, as bill {same}")
        return values

    async def add_bill(self, values: dict[str, Any]) -> Bill:
        values = await self._prepare_bill(values)
        item = Bill(recorded_by=self.by.name, **values)
        self.session.add(item)
        await self._saved(item)
        self._log("bill", item, "added", {"number": {"to": item.number},
                                          "amount": {"to": item.amount}})  # fmt: skip
        return item

    async def change_bill(self, item: Bill, values: dict[str, Any]) -> Bill:
        if item.state != BillState.RECORDED:
            raise SpendingError("It is approved already. Void it and enter it again.")
        values = await self._prepare_bill(values, item)
        if changes := apply_changes(item, values):
            await self._withdraw(BILL, "bill", item)
            self._log("bill", item, "changed", changes)
            tax = await self.session.get(BillTax, item.id)
            if tax and changes.keys() & {
                "amount",
                "tax",
                "vendor",
                "number",
                "billed_on",
                "currency",
            }:
                tax.is_confirmed, tax.basis = False, "The bill was changed after this was confirmed"
        return await self._saved(item)

    async def attach(self, item: Bill, *, filename: str, content: bytes) -> Bill:
        if item.state == BillState.VOID:
            raise SpendingError("This bill was voided")
        if not content:
            raise SpendingError("The file is empty")
        digest = hashlib.sha256(content).hexdigest()
        other = await self.session.scalar(
            select(Bill)
            .join(BillFile, BillFile.bill_id == Bill.id)
            .where(BillFile.sha256 == digest, Bill.state != BillState.VOID)
        )
        if other:
            raise SpendingError(
                f"This file is already attached to bill {other.id}. Is it the same bill twice?"
            )
        self.session.add(
            BillFile(
                bill_id=item.id,
                filename=filename,
                size=len(content),
                sha256=digest,
                content=content,
                added_by=self.by.name,
            )
        )
        if item.state == BillState.RECORDED:
            await self._withdraw(BILL, "bill", item)
        self._log("bill", item, "file_added", {"sha256": {"to": digest}})
        return await self._saved(item)

    async def covered(self, item: Bill) -> bool:
        """Whether an approved order already allows it: same vendor, within its total."""
        order = item.purchase
        if order is None or order.state not in (*COMMITTED, PurchaseState.CLOSED):
            return False
        return await self._billed(order, without=item.id) + item.amount <= order.total

    def _bill_content(self, item: Bill) -> dict[str, Any]:
        fields = ("vendor", "number", "currency", "amount", "billed_on", "purchase_id",
                  "recurring_id", "budget_line_id", "grant_line_id", "milestone_id")  # fmt: skip
        return {f: getattr(item, f) for f in fields} | {"files": [f.sha256 for f in item.files]}

    async def submit_bill(self, item: Bill) -> ApprovalRequest | None:
        """Make a bill payable. ``None`` means its approved order already covers it."""
        if item.state != BillState.RECORDED:
            raise SpendingError(f"This bill is {item.state.value}")
        if not item.files:
            raise SpendingError("Attach the bill first")
        if item.purchase_id:
            # Bills for one order are checked one after another, so that two
            # cannot both be the last to fit.
            await self.purchase(item.purchase_id, lock=True)
        if await self.covered(item):
            item.state = BillState.APPROVED
            order = {"purchase": {"to": item.purchase_id}}
            self._log("bill", item, "approved", order, "Covered by its approved order")
            await self._saved(item)
            return None
        over = " (more than its order allows)" if item.purchase_id else ""
        return await self.approvals.request(
            action=BILL,
            permission=APPROVE,
            subject_type="bill",
            subject_id=item.id,
            content=self._bill_content(item),
            summary=f"Pay {item.vendor} {_money(item.currency, item.amount)}, "
            f"bill {item.number}{over}",
            by=self.by,
            amount=item.amount,
            currency=item.currency,
        )

    async def pay(
        self,
        item: Bill,
        *,
        amount: Decimal,
        paid_on: date,
        bank_reference: str,
        paid_to: str | None = None,
    ) -> Bill:
        """Record a payment a person made at the bank."""
        self.by.require("finance.write")
        if item.state in (BillState.VOID, BillState.PAID):
            raise SpendingError(f"This bill is {item.state.value}")
        self._not_future(paid_on)
        if item.state == BillState.RECORDED:
            request = await self.approvals.consume(
                action=BILL,
                subject_type="bill",
                subject_id=item.id,
                content=self._bill_content(item),
            )
            item.state = BillState.APPROVED
            self._log("bill", item, "approved", {"request": {"to": request.id}})
        left = item.amount - paid(item)
        if amount > left:
            raise SpendingError(f"Only {_money(item.currency, left)} is still owed")
        kept = await kept_back(self.session, item)
        if paid_to != TAX_OFFICE and amount > left - kept:
            raise SpendingError(
                f"{_money(item.currency, kept)} is TDS and goes to the tax office. The vendor "
                f"is owed {_money(item.currency, left - kept)}."
            )
        if any(
            p.undone_at is None and p.bank_reference.casefold() == bank_reference.casefold()
            for p in item.payments
        ):
            raise SpendingError("A payment with this bank reference is already recorded")
        self.session.add(
            BillPayment(
                bill_id=item.id,
                amount=amount,
                paid_on=paid_on,
                paid_to=paid_to,
                bank_reference=bank_reference,
                recorded_by=self.by.name,
            )
        )
        if amount == left:
            item.state = BillState.PAID
        self._log("bill", item, "payment_recorded", {"amount": {"to": amount}}, bank_reference)
        await self._saved(item)
        if item.state == BillState.PAID and item.grant_line_id:
            await self.charge_to_grant(item)
        return item

    async def charge_to_grant(self, item: Bill) -> Bill:
        """Enter a paid bill on the grant's own record of spending.

        If the grant refuses it, the payment still stands: it was made. The
        reason is kept on the bill until somebody settles it.
        """
        if item.state != BillState.PAID or not item.grant_line_id:
            raise SpendingError("Only a paid bill that belongs to a grant can be charged to it")
        if item.grant_expense_id:
            raise SpendingError("It is on the grant already")
        line = await self.session.get(GrantBudgetLine, item.grant_line_id)
        document = f"{item.vendor[:190]}, {item.number}"
        service = Applications(self.session, self.by, self.settings)
        try:
            await service.spend(
                await service.get(line.application_id),
                budget_line_id=line.id,
                amount=item.amount,
                spent_on=max(p.paid_on for p in item.payments if p.undone_at is None),
                document=document,
            )
        except GrantError as exc:
            item.grant_problem = str(exc)
        else:
            item.grant_problem = None
            item.grant_expense_id = await self.session.scalar(
                select(GrantExpense.id).where(GrantExpense.document == document)
            )
            self._log("bill", item, "charged_to_grant", {"grant": {"to": line.application_id}})
        return await self._saved(item)

    async def undo_payment(
        self, item: Bill, payment_id: int, reason: str, *, with_challan: bool = False
    ) -> Bill:
        """A payment entered by mistake. It stays visible and counts for nothing."""
        self.by.require("finance.write")
        payment = next((p for p in item.payments if p.id == payment_id), None)
        if payment is None:
            raise LookupError(f"No payment {payment_id} on this bill")
        if payment.undone_at:
            raise SpendingError("It is undone already")
        if item.grant_expense_id:
            raise SpendingError("This bill is charged to a grant, so its payments stand")
        if payment.paid_to == TAX_OFFICE and not with_challan:
            raise SpendingError("This is TDS. Undo its challan under Tax.")
        payment.undone_at, payment.undone_reason = utcnow(), reason
        await free_line(self.session, "bill_payment", payment.id)
        item.state, item.grant_problem = BillState.APPROVED, None
        self._log("bill", item, "payment_undone", {"amount": {"from": payment.amount}}, reason)
        return await self._saved(item)

    async def void(self, item: Bill, reason: str) -> Bill:
        if item.state == BillState.VOID:
            raise SpendingError("It is void already")
        if paid(item):
            raise SpendingError("Money was paid on it. Undo a payment entered by mistake first.")
        if item.state != BillState.RECORDED:
            self.by.require("finance.write")
        await self._withdraw(BILL, "bill", item)
        item.state, item.void_reason = BillState.VOID, reason
        self._log("bill", item, "voided", None, reason)
        return await self._saved(item)

    # -- cash and monthly costs -----------------------------------------------------------

    async def record_balance(
        self, *, on: date, currency: str, amount: Decimal, source: str
    ) -> CashBalance:
        self.by.require("finance.write")
        self._not_future(on)
        item = await self.session.scalar(
            select(CashBalance).where(CashBalance.on == on, CashBalance.currency == currency)
        )
        before = item.amount if item else None
        if item is None:
            item = CashBalance(on=on, currency=currency)
            self.session.add(item)
        item.amount, item.source, item.recorded_by = amount, source, self.by.name
        await self.session.flush()
        self._log("cash_balance", item, "recorded", {str(on): {"from": before, "to": amount}})
        return await self._saved(item)

    async def _check_recurring(self, values: dict[str, Any], item: RecurringCost | None) -> None:
        self.by.require("finance.write")
        start = values.get("starts_on", item.starts_on if item else None)
        end = values.get("ends_on", item.ends_on if item else None)
        if end and end < start:
            raise SpendingError("It cannot end before it starts")
        if name := values.get("name"):
            taken = await self.session.scalar(
                select(RecurringCost.id).where(RecurringCost.name == name)
            )
            if taken and (item is None or taken != item.id):
                raise SpendingError(f"There is already a monthly cost called {name}")

    async def add_recurring(self, values: dict[str, Any]) -> RecurringCost:
        await self._check_recurring(values, None)
        item = RecurringCost(recorded_by=self.by.name, **values)
        self.session.add(item)
        await self._saved(item)
        self._log("monthly_cost", item, "added", {"name": {"to": item.name}})
        return item

    async def change_recurring(self, item: RecurringCost, values: dict) -> RecurringCost:
        await self._check_recurring(values, item)
        if changes := apply_changes(item, values):
            self._log("monthly_cost", item, "changed", changes)
        return await self._saved(item)


# -- the outlook --------------------------------------------------------------------------


async def _once(session: AsyncSession) -> dict[str, list[Cost]]:
    """Everything recorded that will cost money and has not been paid yet, by currency."""
    found: dict[str, list[Cost]] = {}

    def add(currency: str, *values: Any) -> None:
        found.setdefault(currency, []).append(Cost(*values))

    owed = Bill.state.in_([BillState.RECORDED, BillState.APPROVED])
    for bill in (await session.scalars(select(Bill).where(owed))).unique():
        if left := bill.amount - paid(bill):
            add(bill.currency, "bill", f"{bill.vendor}, {bill.number}", left,
                bill.due_on or bill.billed_on, f"#/spending/bills/{bill.id}")  # fmt: skip

    billed = dict(
        (
            await session.execute(
                select(Bill.purchase_id, func.sum(Bill.amount))
                .where(Bill.state != BillState.VOID, Bill.purchase_id.is_not(None))
                .group_by(Bill.purchase_id)
            )
        ).all()
    )
    orders = await session.scalars(select(Purchase).where(Purchase.state.in_(COMMITTED)))
    for order in orders.unique():
        if (left := order.total - billed.get(order.id, ZERO)) > 0:
            add(order.currency, "order", f"{order.title}, {order.vendor}", left,
                order.needed_by or today(), f"#/spending/purchases/{order.id}")  # fmt: skip

    used = await usage(session, "milestone_id")
    plan = await session.scalars(
        select(Milestone)
        .join(Milestone.project)
        .where(
            Milestone.state.in_(OPEN_MILESTONES),
            Milestone.planned_cost.is_not(None),
            Project.state == ProjectState.ACTIVE,
        )
    )
    for item in plan.unique():
        use = used.get(item.id, NOTHING)
        if (left := item.planned_cost - use["committed"] - use["billed"]) > 0:
            add(item.project.currency, "milestone", f"{item.project.name}: {item.title}", left,
                item.due_on, f"#/projects/milestones/{item.id}")  # fmt: skip
    return found


async def _arrived(session: AsyncSession, currency: str, after: date) -> Decimal:
    """Money recorded as in the bank since a date: grants, investments and customers."""
    grants = await session.scalar(
        select(func.sum(GrantMilestone.received_amount))
        .join(GrantApplication, GrantApplication.id == GrantMilestone.application_id)
        .where(GrantApplication.currency == currency, GrantMilestone.received_on > after)
    )
    invested = await session.scalar(
        select(func.sum(Commitment.amount)).where(
            Commitment.status == CommitmentStatus.WIRED,
            Commitment.currency == currency,
            Commitment.wired_at > end_of(after),
        )
    )
    customers = None
    if currency == "INR":
        customers = await session.scalar(
            select(func.sum(InvoiceReceipt.amount)).where(
                InvoiceReceipt.received_on > after, InvoiceReceipt.undone_at.is_(None)
            )
        )
    return (grants or ZERO) + (invested or ZERO) + (customers or ZERO)


async def _hoped_for(session: AsyncSession, currency: str) -> list[dict[str, str]]:
    """Money agreed and not received. Shown beside the runway, never inside it."""
    rows = await session.execute(
        select(GrantMilestone, GrantApplication.programme)
        .join(GrantApplication, GrantApplication.id == GrantMilestone.application_id)
        .where(
            GrantApplication.state == GrantState.AWARDED,
            GrantApplication.currency == currency,
            GrantMilestone.received_on.is_(None),
            GrantMilestone.amount > 0,
        )
        .order_by(GrantMilestone.due_on)
    )
    found = [
        {"label": f"{programme}: {m.title}", "amount": str(m.amount), "on": str(m.due_on)}
        for m, programme in rows
    ]
    signed = await session.scalars(
        select(Commitment)
        .where(
            Commitment.status.in_([CommitmentStatus.HARD, CommitmentStatus.SIGNED]),
            Commitment.currency == currency,
        )
        .order_by(Commitment.id)
    )
    return found + [
        {"label": f"{c.investor_name} ({c.status.value})", "amount": str(c.amount), "on": ""}
        for c in signed
    ]


async def _past_pace(session: AsyncSession, currency: str, on: date) -> Decimal | None:
    """Average paid in each of the last three whole months, or fewer if there are fewer."""
    month = func.to_char(BillPayment.paid_on, "YYYY-MM").label("month")
    rows = await session.execute(
        select(month, func.sum(BillPayment.amount))
        .join(Bill, Bill.id == BillPayment.bill_id)
        .where(Bill.currency == currency, BillPayment.undone_at.is_(None))
        .group_by("month")
    )
    by_month = dict(rows.all())
    three_ago = date(on.year - (on.month <= 3), (on.month - 4) % 12 + 1, 1)
    whole = [m for m in months_from(three_ago, 3) if by_month and m >= min(by_month)]
    if not whole:
        return None
    return (sum((by_month.get(m, ZERO) for m in whole), ZERO) / len(whole)).quantize(CENT)


async def outlook(session: AsyncSession) -> dict[str, Any]:
    """Cash now and how long it lasts, for each currency held.

    Worked out afresh each time from the last bank balance and everything
    recorded since, so it follows every bill, order and change of plan.
    """
    on = today()
    once = await _once(session)
    costs = list(await session.scalars(select(RecurringCost).order_by(RecurringCost.name)))
    billed: dict[int, set[str]] = {}
    for cost_id, day in await session.execute(
        select(Bill.recurring_id, Bill.billed_on).where(
            Bill.recurring_id.is_not(None), Bill.state != BillState.VOID
        )
    ):
        billed.setdefault(cost_id, set()).add(month_of(day))
    balances = await session.scalars(
        select(CashBalance)
        .distinct(CashBalance.currency)
        .order_by(CashBalance.currency, CashBalance.on.desc())
    )
    held = []
    for balance in balances:
        currency = balance.currency
        gone = await session.scalar(
            select(func.coalesce(func.sum(BillPayment.amount), 0))
            .join(Bill, Bill.id == BillPayment.bill_id)
            .where(
                Bill.currency == currency,
                BillPayment.undone_at.is_(None),
                BillPayment.paid_on > balance.on,
            )
        )
        arrived = await _arrived(session, currency, balance.on)
        plan = look_ahead(
            balance.amount + arrived - gone,
            today=on,
            balance_on=balance.on,
            once=once.get(currency, ()),
            monthly=[
                Monthly(c.name, c.amount, c.starts_on, c.ends_on, billed.get(c.id, ()))
                for c in costs
                if c.currency == currency
            ],
        )
        pace = await _past_pace(session, currency, on)
        warnings = []
        if on - balance.on > STALE_BALANCE:
            warnings.append(
                f"The bank balance is {(on - balance.on).days} days old. Record a new one."
            )
        if plan.unrecorded:
            warnings.append(
                "Some monthly costs have no bill since the balance was read. They are counted as "
                "still owed."
            )
        if not any(c.currency == currency for c in costs):
            warnings.append("No monthly costs are recorded, such as salaries and rent.")
        held.append(
            {
                "currency": currency,
                "balance": {
                    "amount": str(balance.amount),
                    "on": str(balance.on),
                    "source": balance.source,
                    "recorded_by": balance.recorded_by,
                },
                "arrived_since": str(arrived),
                "paid_since": str(gone),
                **plan.as_dict(),
                "past_monthly_spend": None if pace is None else str(pace),
                "not_counted": await _hoped_for(session, currency),
                "coming": [
                    {"kind": c.kind, "label": c.label, "amount": str(c.amount), "on": str(c.on),
                     "link": c.link}
                    for c in sorted(once.get(currency, ()), key=lambda c: c.on)
                ],
                "warnings": warnings,
            }
        )  # fmt: skip
    known = {h["currency"] for h in held}
    others = sorted((set(once) | {c.currency for c in costs}) - known)
    return {
        "currencies": held,
        #: Costs in these are in nobody's runway.
        "without_balance": others,
        "note": "A management estimate from recorded bills, orders, monthly costs and planned "
        "milestone costs. It is not the accounts, and money not yet received is left out. "
        "Investors are given only figures from approved accounts.",
    }


# -- lists for people --------------------------------------------------------------------------


async def bills_due(session: AsyncSession, until: date, by: Principal) -> list[Bill]:
    rows = await session.scalars(
        select(Bill)
        .where(
            Bill.state.in_([BillState.RECORDED, BillState.APPROVED]),
            func.coalesce(Bill.due_on, Bill.billed_on) <= until,
            *seen_by(by, Bill),
        )
        .order_by(func.coalesce(Bill.due_on, Bill.billed_on), Bill.id)
    )
    return list(rows.unique())


async def approved_waiting(
    session: AsyncSession, actions: Iterable[str]
) -> list[tuple[str, int, str, str]]:
    """Approved, and not carried out yet: (kind, id, summary, asked for by)."""
    rows = await session.scalars(
        select(ApprovalRequest)
        .where(
            ApprovalRequest.state == ApprovalState.APPROVED,
            ApprovalRequest.action.in_(list(actions)),
        )
        .order_by(ApprovalRequest.id)
    )
    return [(r.subject_type, int(r.subject_id), r.summary, r.requested_by) for r in rows]


async def over_budget(session: AsyncSession) -> list[tuple[BudgetLine, Decimal]]:
    """Categories where bills and orders passed the agreed amount, and by how much."""
    used = await usage(session, "budget_line_id")
    lines = await session.scalars(select(BudgetLine).where(BudgetLine.id.in_(used)))
    found = []
    for line in lines.unique():
        gone = used[line.id]["committed"] + used[line.id]["billed"]
        if gone > line.amount and line.budget.state == BudgetState.ACTIVE:
            found.append((line, gone - line.amount))
    return found


async def bills_csv(session: AsyncSession, by: Principal, start: date, end: date) -> bytes:
    """Bills dated in a period, one row each, for the accountant."""
    rows = await session.scalars(
        select(Bill)
        .where(Bill.billed_on.between(start, end), *seen_by(by, Bill))
        .order_by(Bill.billed_on, Bill.id)
    )
    text = io.StringIO()
    writer = csv.writer(text)
    writer.writerow(
        ["bill id", "vendor", "number", "date", "due", "currency", "amount", "tax", "state",
         "paid", "last paid on", "bank references", "budget", "category", "project", "milestone",
         "monthly cost", "files"]
    )  # fmt: skip
    count = 0
    for bill in rows.unique():
        count += 1
        live = [p for p in bill.payments if p.undone_at is None]
        line, step = bill.budget_line, bill.milestone
        project = step.project if step else line.budget.project if line else None
        writer.writerow(
            safe_cell(v)
            for v in [
                bill.id, bill.vendor, bill.number, bill.billed_on, bill.due_on, bill.currency,
                bill.amount, bill.tax, bill.state.value, paid(bill),
                max((p.paid_on for p in live), default=None),
                "; ".join(p.bank_reference for p in live),
                line.budget.name if line else None, line.category if line else None,
                project.name if project else None, step.title if step else None,
                bill.recurring.name if bill.recurring else None, len(bill.files),
            ]
        )  # fmt: skip
    record(session, by, "bills.exported", "bill", "all",
           {"rows": {"to": count}, "from": {"to": start}, "until": {"to": end}})  # fmt: skip
    return ("\ufeff" + text.getvalue()).encode()
