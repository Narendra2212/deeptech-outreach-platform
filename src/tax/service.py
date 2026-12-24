"""Rules of the tax papers.

The platform sorts, adds up, compares and reminds. Whether a tax applies is
decided by a person, from a rate another person confirmed. Finished papers are
approved by the accountant. Returns and payments are made by people elsewhere.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.compliance.models import EvidenceKind, FilingState
from src.compliance.service import Register, today
from src.config.settings import Settings
from src.core.approvals import ApprovalService
from src.core.audit import apply_changes, json_safe, record
from src.core.identity import Principal
from src.core.models import ApprovalRequest
from src.crm.directory import safe_cell
from src.database.types import utcnow
from src.spending.models import Bill, BillState
from src.spending.service import TAX_OFFICE, Spending, free_line, paid
from src.tax import rules
from src.tax.models import (
    BillTax,
    Credit,
    Deduct,
    InvoiceReceipt,
    InvoiceState,
    PaperState,
    PortalEntry,
    PortalState,
    SalesInvoice,
    Supply,
    TaxKind,
    TaxPaper,
    TaxProfile,
    TaxRate,
    TdsDeposit,
)
from src.tax.rules import ROUNDING, ZERO, TaxError

PAPER = "tax.paper.close"
APPROVE = "tax.approve"
#: Sorts and adds up. It cannot confirm a rate, a bill or a paper.
PREPARER = Principal("tax paper preparation", frozenset({"tax.write", "compliance.write"}))
HEADS = ("cgst", "sgst", "igst", "cess")
NOTE = (
    "A working paper from what is recorded here. It is not a return and files nothing. "
    "The accountant decides how credit is set off, and files on the portal."
)

_GST_FIELDS = {"supply", "vendor_gstin", "place", "hsn_sac", "taxable", *HEADS, "credit",
               "credit_reason"}  # fmt: skip
_TDS_FIELDS = {"tds", "tds_reason", "tds_rate_id", "tds_percent", "tds_base", "tds_amount",
               "tds_on"}  # fmt: skip


def _sums(rows: Iterable[Any]) -> dict[str, Decimal]:
    total = dict.fromkeys(("taxable", *HEADS), ZERO)
    for row in rows:
        sign = -1 if getattr(row, "kind", None) == "credit_note" else 1
        for name in total:
            total[name] += sign * getattr(row, name)
    return total


class TaxDesk:
    def __init__(self, session: AsyncSession, by: Principal, settings: Settings):
        self.session = session
        self.by = by
        self.settings = settings
        self.approvals = ApprovalService(session)

    def _log(self, kind: str, key: Any, action: str, changes=None, reason=None) -> None:
        record(self.session, self.by, f"{kind}.{action}", kind, key, changes, reason)

    async def _saved(self, item: Any) -> Any:
        await self.session.flush()
        await self.session.refresh(item)
        return item

    # -- the company's registrations -------------------------------------------------

    async def profile(self) -> TaxProfile | None:
        return await self.session.get(TaxProfile, 1)

    async def set_profile(self, values: dict[str, Any]) -> TaxProfile:
        if values.get("gstin"):
            values["gstin"] = rules.gstin(values["gstin"])
        if values.get("tan"):
            values["tan"] = rules.tan(values["tan"])
        item = await self.profile()
        if item is None:
            if not values.get("legal_name"):
                raise TaxError("Enter the registered name")
            item = TaxProfile(id=1, updated_by=self.by.name, **values)
            self.session.add(item)
            changes = {k: {"to": v} for k, v in values.items()}
        else:
            changes = apply_changes(item, values)
            item.updated_by = self.by.name
        if changes:
            self._log("tax_profile", 1, "changed", changes)
        return await self._saved(item)

    # -- rates ---------------------------------------------------------------------------

    async def add_rate(self, values: dict[str, Any]) -> TaxRate:
        """A rate someone read in an official source. It waits for a second person."""
        same = await self.session.scalars(
            select(TaxRate).where(TaxRate.kind == values["kind"], TaxRate.code == values["code"])
        )
        start, end = values["starts_on"], values.get("ends_on")
        for other in same:
            if (end is None or other.starts_on <= end) and (
                other.ends_on is None or other.ends_on >= start
            ):
                raise TaxError(
                    f"{other.code} already has a rate from {other.starts_on}. End that one first."
                )
        item = TaxRate(added_by=self.by.name, **values)
        self.session.add(item)
        await self._saved(item)
        self._log("tax_rate", item.id, "added", {item.code: {"to": item.percent}})
        return item

    async def confirm_rate(self, item: TaxRate) -> TaxRate:
        self.by.require(APPROVE)
        if item.confirmed_at:
            raise TaxError("It is confirmed already")
        if not self.by.verified or self.by.name == item.added_by:
            raise TaxError("A second person checks it against the source, signed in as themselves")
        item.confirmed_by, item.confirmed_at = self.by.name, utcnow()
        self._log("tax_rate", item.id, "confirmed", {item.code: {"to": item.percent}})
        return await self._saved(item)

    async def end_rate(self, item: TaxRate, on: date) -> TaxRate:
        if on < item.starts_on:
            raise TaxError("It cannot end before it starts")
        before, item.ends_on = item.ends_on, on
        self._log("tax_rate", item.id, "ended", {"ends_on": {"from": before, "to": on}})
        return await self._saved(item)

    async def delete_rate(self, item: TaxRate) -> None:
        if item.confirmed_at:
            raise TaxError("It was confirmed, so it is ended and not removed")
        self._log("tax_rate", item.id, "removed", {item.code: {"from": item.percent}})
        await self.session.delete(item)
        await self.session.flush()

    async def _rate(self, rate_id: int | None, on: date) -> TaxRate:
        item = await self.session.get(TaxRate, rate_id or 0)
        if item is None or item.kind != TaxKind.TDS:
            raise TaxError("Choose which TDS rate applies")
        if not item.confirmed_at:
            raise TaxError(f"The rate for {item.code} is not confirmed yet")
        if on < item.starts_on or (item.ends_on and on > item.ends_on):
            raise TaxError(f"The rate for {item.code} does not cover {on}")
        return item

    # -- closed months ----------------------------------------------------------------------

    async def _open(self, kind: TaxKind, *periods: str | None) -> None:
        closed = await self.session.scalar(
            select(TaxPaper.period).where(
                TaxPaper.kind == kind,
                TaxPaper.period.in_([p for p in periods if p]),
                TaxPaper.state == PaperState.FINAL,
            )
        )
        if closed:
            raise TaxError(
                f"The {kind.value.upper()} paper of {closed} is final. Open it again first."
            )

    # -- bills --------------------------------------------------------------------------------

    async def bill(self, bill_id: int) -> Bill:
        item = await self.session.get(Bill, bill_id)
        if item is None:
            raise LookupError(f"No bill {bill_id}")
        return item

    async def set_bill(self, bill: Bill, values: dict[str, Any]) -> BillTax:
        """What a person confirms about one bill."""
        if bill.state == BillState.VOID:
            raise TaxError("This bill was voided")
        item = await self.session.get(BillTax, bill.id)
        now = {
            c.key: getattr(item, c.key) if item else None for c in BillTax.__table__.columns
        } | values
        now = await self._checked(bill, now, item)
        fields = {k: now[k] for k in _GST_FIELDS | _TDS_FIELDS}
        if item is None:
            item = BillTax(bill_id=bill.id, updated_by=self.by.name, bill=bill, **fields)
            self.session.add(item)
            changed, changes = set(fields), {"supply": {"to": item.supply}}
        else:
            changes = apply_changes(item, fields)
            changed = set(changes) if item.is_confirmed else set(fields)
        if changed & _GST_FIELDS:
            entries = await self._entries_of(bill.id)
            await self._open(
                TaxKind.GST, rules.period_of(bill.billed_on), *(e.period for e in entries)
            )
        if changed & _TDS_FIELDS:
            was = (changes.get("tds_on") or {}).get("from")
            days = [d for d in (item.tds_on, was) if d]
            await self._open(TaxKind.TDS, *(rules.period_of(d) for d in days))
        item.is_confirmed, item.basis, item.updated_by = True, None, self.by.name
        self._log("bill_tax", bill.id, "confirmed", changes)
        await self._saved(item)
        await self.match_portal()
        return item

    async def _checked(self, bill: Bill, now: dict[str, Any], item: BillTax | None) -> dict:
        for name in ("taxable", *HEADS, "tds_amount"):
            now[name] = now[name] or ZERO
        now["credit"] = now["credit"] or Credit.UNDECIDED
        now["tds"] = now["tds"] or Deduct.UNDECIDED
        if not now["supply"]:
            raise TaxError("Say how the bill stands under GST")
        if now["vendor_gstin"]:
            now["vendor_gstin"] = rules.gstin(now["vendor_gstin"])
        if now["place"]:
            rules.state(now["place"])
        gst = sum((now[h] for h in HEADS), ZERO)
        rupees = bill.currency == "INR"
        if now["supply"] in (Supply.NOT_TAXED, Supply.UNREGISTERED):
            if gst:
                raise TaxError("A bill without GST has no GST amounts")
            if now["supply"] == Supply.UNREGISTERED and now["vendor_gstin"]:
                raise TaxError("A vendor with a GSTIN is registered")
            now["credit"] = Credit.UNDECIDED
        else:
            if not gst or not now["place"]:
                raise TaxError("Enter the GST amounts and the place of supply")
            if now["supply"] == Supply.TAXED and not now["vendor_gstin"]:
                raise TaxError("Enter the vendor's GSTIN from the bill")
            home = (now["vendor_gstin"] or "")[:2] or None
            rules.check_gst(home, now["place"], now["cgst"], now["sgst"], now["igst"])
        if rupees and now["supply"] == Supply.TAXED:
            if now["taxable"] + gst > bill.amount + ROUNDING:
                raise TaxError(f"That is more than the bill, INR {bill.amount:,.2f}")
            if bill.tax is not None and abs(gst - bill.tax) > ROUNDING:
                raise TaxError(f"The bill was entered with INR {bill.tax:,.2f} tax")
        elif rupees and now["taxable"] > bill.amount + ROUNDING:
            raise TaxError(f"That is more than the bill, INR {bill.amount:,.2f}")
        if now["credit"] == Credit.BLOCKED and not now["credit_reason"]:
            raise TaxError("Say why the credit is blocked")
        return await self._checked_tds(bill, now, item)

    async def _checked_tds(self, bill: Bill, now: dict, item: BillTax | None) -> dict:
        if now["tds"] != Deduct.DEDUCT:
            if item and item.deposit_id:
                raise TaxError("The TDS of this bill is paid already. Undo the challan first.")
            now |= {"tds_amount": ZERO, "tds_on": None, "tds_percent": None}
            if now["tds"] == Deduct.NOT_NEEDED and not now["tds_reason"]:
                raise TaxError("Say why no TDS is deducted")
            return now
        if not now["tds_on"]:
            now["tds_on"] = bill.billed_on
        rate = await self._rate(now["tds_rate_id"], now["tds_on"])
        if now["tds_percent"] is None:
            now["tds_percent"] = rate.percent
        if now["tds_percent"] != rate.percent and not now["tds_reason"]:
            raise TaxError(f"The rate is {rate.percent.normalize():f}%. Say why another is used.")
        # GST is left out of the base when the bill shows it apart.
        now["tds_base"] = now["tds_base"] or now["taxable"] or bill.amount
        if bill.currency == "INR" and now["tds_base"] > bill.amount:
            raise TaxError("TDS is worked out on at most the whole bill")
        amount = rules.percent_of(now["tds_base"], now["tds_percent"])
        if not now["tds_amount"]:
            now["tds_amount"] = amount
        if abs(now["tds_amount"] - amount) > ROUNDING:
            raise TaxError(f"{now['tds_percent']:f}% of that is INR {amount:,.2f}")
        if not now["tds_amount"]:
            raise TaxError("The TDS comes to nothing. Record that none is needed.")
        if item and item.deposit_id:
            if now["tds_amount"] != item.tds_amount:
                raise TaxError("The TDS of this bill is paid already. Undo the challan first.")
        elif bill.currency == "INR" and paid(bill) + now["tds_amount"] > bill.amount:
            raise TaxError("The vendor was already paid the part that should be kept back")
        return now

    async def suggest(self, bill: Bill) -> BillTax | None:
        """Fill in what the portal or the vendor's last bill already says."""
        if await self.session.get(BillTax, bill.id) or bill.state == BillState.VOID:
            return None
        values: dict[str, Any] = {}
        entry = await self._portal_for(bill)
        last = await self.session.scalar(
            select(BillTax)
            .join(Bill)
            .where(Bill.vendor_key == bill.vendor_key, BillTax.is_confirmed.is_(True))
            .order_by(Bill.billed_on.desc(), Bill.id.desc())
            .limit(1)
        )
        if entry:
            reverse = Supply.REVERSE_CHARGE if entry.reverse_charge else Supply.TAXED
            values = {name: getattr(entry, name) for name in ("taxable", *HEADS, "place")}
            values |= {"supply": reverse, "vendor_gstin": entry.gstin,
                       "basis": f"The GST portal's statement of {entry.period}"}  # fmt: skip
        elif last:
            values = {"supply": last.supply, "vendor_gstin": last.vendor_gstin,
                      "place": last.place, "basis": f"The vendor's bill {last.bill.number}"}  # fmt: skip
            if bill.tax and bill.currency == "INR" and last.vendor_gstin and last.place:
                gst = rules.split(bill.tax, last.vendor_gstin[:2], last.place)
                values |= gst | {"taxable": bill.amount - bill.tax}
            elif last.supply in (Supply.NOT_TAXED, Supply.UNREGISTERED):
                values["taxable"] = bill.amount
        if not values:
            return None
        if last:
            values["hsn_sac"] = last.hsn_sac
            if last.tds != Deduct.UNDECIDED:
                values |= {"tds": last.tds, "tds_rate_id": last.tds_rate_id,
                           "tds_reason": last.tds_reason}  # fmt: skip
        item = BillTax(bill_id=bill.id, bill=bill, updated_by=self.by.name, **values)
        self.session.add(item)
        return await self._saved(item)

    async def suggest_all(self) -> int:
        rows = await self.session.scalars(
            select(Bill)
            .outerjoin(BillTax, BillTax.bill_id == Bill.id)
            .where(BillTax.bill_id.is_(None), Bill.state != BillState.VOID)
            .order_by(Bill.id)
        )
        return sum([bool(await self.suggest(bill)) for bill in list(rows.unique())])

    async def year_so_far(self, item: BillTax) -> dict[str, Any] | None:
        """How the vendor stands against the limits of the chosen TDS rate."""
        if item.rate is None:
            return None
        start = rules.year_start(item.bill.billed_on)
        end = date(start.year + 1, 3, 31)
        total = await self.session.scalar(
            select(func.sum(func.coalesce(BillTax.tds_base, BillTax.taxable)))
            .join(Bill)
            .where(
                Bill.vendor_key == item.bill.vendor_key,
                BillTax.tds_rate_id == item.tds_rate_id,
                BillTax.is_confirmed.is_(True),
                Bill.state != BillState.VOID,
                Bill.billed_on.between(start, end),
            )
        )
        total = total or ZERO
        base = item.tds_base or item.taxable
        over = [
            words
            for limit, amount, words in (
                (item.rate.single_limit, base, "one bill"),
                (item.rate.yearly_limit, total, "the year"),
            )
            if limit is not None and amount > limit
        ]
        return {"total": total, "single_limit": item.rate.single_limit,
                "yearly_limit": item.rate.yearly_limit, "over": over}  # fmt: skip

    # -- the portal's statement ----------------------------------------------------------------

    async def _entries_of(self, bill_id: int) -> list[PortalEntry]:
        return list(
            await self.session.scalars(select(PortalEntry).where(PortalEntry.bill_id == bill_id))
        )

    async def _portal_for(self, bill: Bill) -> PortalEntry | None:
        """An entry with this bill's number, value and date, when there is exactly one."""
        entries = await self.session.scalars(
            select(PortalEntry).where(
                PortalEntry.number_key == rules.number_key(bill.number),
                PortalEntry.dated == bill.billed_on,
                PortalEntry.bill_id.is_(None),
                PortalEntry.kind == "invoice",
                func.abs(PortalEntry.value - bill.amount) <= ROUNDING,
            )
        )
        found = list(entries)
        return found[0] if len(found) == 1 and bill.currency == "INR" else None

    async def read_portal(self, content: bytes) -> dict[str, Any]:
        """Take in a GSTR-2B file, and compare it with the bills."""
        statement = rules.read_statement(content)
        profile = await self.profile()
        if profile is None or not profile.gstin:
            raise TaxError("First enter the company's GSTIN")
        if statement.gstin != profile.gstin:
            raise TaxError(f"This statement belongs to {statement.gstin}, not to the company")
        await self._open(TaxKind.GST, statement.period)
        held = {
            (e.kind, e.gstin, e.number_key): e
            for e in await self.session.scalars(
                select(PortalEntry).where(PortalEntry.period == statement.period)
            )
        }
        added = changed = 0
        for d in statement.documents:
            values = vars(d) | {"number_key": rules.number_key(d.number)}
            entry = held.pop((d.kind, d.gstin, values["number_key"]), None)
            if entry is None:
                self.session.add(PortalEntry(period=statement.period, **values))
                added += 1
            elif apply_changes(entry, values):
                entry.state = PortalState.NO_BILL if entry.bill_id is None else entry.state
                changed += 1
        # The portal can issue the month again. What it no longer lists is not owed.
        for entry in held.values():
            await self.session.delete(entry)
        await self.session.flush()
        counts = {"documents": len(statement.documents), "added": added, "changed": changed,
                  "removed": len(held), "not_read": statement.not_read}  # fmt: skip
        self._log(
            "gst_statement", statement.period, "read", {k: {"to": v} for k, v in counts.items()}
        )
        suggested = await self.suggest_all()
        return counts | {"period": statement.period, "suggested": suggested} | (
            await self.match_portal()
        )  # fmt: skip

    async def match_portal(self) -> dict[str, int]:
        """Tie portal entries to bills with the same vendor and number."""
        entries = await self.session.scalars(
            select(PortalEntry).where(PortalEntry.state != PortalState.SETTLED)
        )
        rows = await self.session.scalars(
            select(BillTax)
            .join(Bill)
            .where(BillTax.vendor_gstin.is_not(None), Bill.state != BillState.VOID)
        )
        by_key = {(t.vendor_gstin, rules.number_key(t.bill.number)): t for t in rows.unique()}
        counts = {"matched": 0, "differs": 0, "no_bill": 0}
        closed = set(
            await self.session.scalars(
                select(TaxPaper.period).where(
                    TaxPaper.kind == TaxKind.GST, TaxPaper.state == PaperState.FINAL
                )
            )
        )
        for entry in entries:
            if entry.period not in closed:
                tax = None
                if entry.kind == "invoice":
                    tax = by_key.get((entry.gstin, entry.number_key))
                entry.bill_id = tax.bill_id if tax else None
                entry.note = _difference(entry, tax) if tax else None
                entry.state = (
                    PortalState.NO_BILL if tax is None
                    else PortalState.DIFFERS if entry.note
                    else PortalState.MATCHED
                )  # fmt: skip
            counts[entry.state.value] += 1
        await self.session.flush()
        return counts

    async def settle_entry(self, entry: PortalEntry, note: str) -> PortalEntry:
        """A person says why it stays without a bill, for example a private purchase."""
        await self._open(TaxKind.GST, entry.period)
        entry.state, entry.note = PortalState.SETTLED, note
        self._log(
            "gst_statement", entry.period, "entry_settled", {"document": {"to": entry.number}}, note
        )
        return await self._saved(entry)

    async def unsettle_entry(self, entry: PortalEntry) -> PortalEntry:
        await self._open(TaxKind.GST, entry.period)
        if entry.state != PortalState.SETTLED:
            raise TaxError("Nothing was decided about it")
        entry.state, entry.note = PortalState.NO_BILL, None
        await self.match_portal()
        self._log("gst_statement", entry.period, "entry_opened", {"document": {"to": entry.number}})
        return await self._saved(entry)

    # -- invoices issued ---------------------------------------------------------------------------

    async def add_invoice(self, values: dict[str, Any]) -> SalesInvoice:
        profile = await self.profile()
        rules.state(values["place"])
        if values.get("customer_gstin"):
            values["customer_gstin"] = rules.gstin(values["customer_gstin"])
        if values["issued_on"] > today():
            raise TaxError("The date is in the future")
        if values.get("due_on") and values["due_on"] < values["issued_on"]:
            raise TaxError("It cannot be due before its own date")
        heads = [values.get(h) or ZERO for h in HEADS]
        if any(heads) and (profile is None or not profile.gstin):
            raise TaxError("A company without a GSTIN cannot charge GST")
        home = profile.gstin[:2] if profile and profile.gstin else None
        rules.check_gst(home, values["place"], *heads[:3])
        if values["taxable"] + sum(heads) <= 0:
            raise TaxError("The invoice has no amount")
        await self._open(TaxKind.GST, rules.period_of(values["issued_on"]))
        if await self.session.scalar(
            select(SalesInvoice.id).where(SalesInvoice.number == values["number"])
        ):
            raise TaxError(f"Invoice {values['number']} is recorded already")
        item = SalesInvoice(recorded_by=self.by.name, receipts=[], **values)
        self.session.add(item)
        await self._saved(item)
        self._log("sales_invoice", item.id, "added", {"number": {"to": item.number},
                                                      "total": {"to": item.total}})  # fmt: skip
        return item

    async def cancel_invoice(self, item: SalesInvoice, reason: str) -> SalesInvoice:
        if item.state == InvoiceState.CANCELLED:
            raise TaxError("It is cancelled already")
        if any(r.undone_at is None for r in item.receipts):
            raise TaxError("Money was received for it. It needs a credit note from the accountant.")
        await self._open(TaxKind.GST, rules.period_of(item.issued_on))
        item.state, item.cancel_reason = InvoiceState.CANCELLED, reason
        self._log("sales_invoice", item.id, "cancelled", None, reason)
        return await self._saved(item)

    async def receive(
        self, item: SalesInvoice, *, amount: Decimal, withheld: Decimal, received_on: date,
        bank_reference: str,
    ) -> InvoiceReceipt:  # fmt: skip
        """Money that is in the bank."""
        self.by.require("finance.write")
        if item.state != InvoiceState.ISSUED:
            raise TaxError("This invoice is cancelled")
        if received_on > today():
            raise TaxError("The date is in the future")
        if amount + withheld > item.left:
            raise TaxError(f"Only INR {item.left:,.2f} is still owed")
        entry = InvoiceReceipt(
            invoice_id=item.id, amount=amount, withheld=withheld, received_on=received_on,
            bank_reference=bank_reference, recorded_by=self.by.name,
        )  # fmt: skip
        self.session.add(entry)
        self._log(
            "sales_invoice", item.id, "money_received", {"amount": {"to": amount}}, bank_reference
        )
        await self._saved(entry)
        await self._saved(item)
        return entry

    async def undo_receipt(self, item: SalesInvoice, receipt_id: int, reason: str) -> SalesInvoice:
        self.by.require("finance.write")
        entry = next((r for r in item.receipts if r.id == receipt_id), None)
        if entry is None:
            raise LookupError(f"No receipt {receipt_id} on this invoice")
        if entry.undone_at:
            raise TaxError("It is undone already")
        entry.undone_at, entry.undone_reason = utcnow(), reason
        await free_line(self.session, "customer_payment", entry.id)
        self._log(
            "sales_invoice", item.id, "receipt_undone", {"amount": {"from": entry.amount}}, reason
        )
        return await self._saved(item)

    # -- TDS paid to the tax office -------------------------------------------------------------------

    async def _undeposited(self, period: str) -> list[BillTax]:
        first, last = rules.bounds(period)
        rows = await self.session.scalars(
            select(BillTax)
            .join(Bill)
            .where(
                BillTax.is_confirmed.is_(True),
                BillTax.tds == Deduct.DEDUCT,
                BillTax.tds_on.between(first, last),
                BillTax.deposit_id.is_(None),
                Bill.state != BillState.VOID,
            )
            .order_by(BillTax.tds_on, BillTax.bill_id)
            .with_for_update(of=BillTax)
        )
        return list(rows.unique())

    async def deposit(self, values: dict[str, Any]) -> TdsDeposit:
        """Record a challan a person paid. Each bill's TDS counts as paid with it."""
        self.by.require("finance.write")
        rules.period(values["period"])
        bill_ids = values.pop("bill_ids", None)
        if values["paid_on"] > today():
            raise TaxError("The date is in the future")
        rows = await self._undeposited(values["period"])
        if bill_ids:
            rows = [r for r in rows if r.bill_id in bill_ids]
            if len(rows) != len(set(bill_ids)):
                raise TaxError("One of those bills has no TDS waiting for that month")
        if not rows:
            raise TaxError("No TDS is waiting to be paid for that month")
        owed = sum((r.tds_amount for r in rows), ZERO)
        if owed != values["tax"]:
            raise TaxError(
                f"The bills add up to INR {owed:,.2f}. Choose the bills this challan paid."
            )
        item = TdsDeposit(recorded_by=self.by.name, **values)
        self.session.add(item)
        await self._saved(item)
        spending = Spending(self.session, self.by, self.settings)
        for row in rows:
            row.deposit_id = item.id
            await spending.pay(
                await spending.bill(row.bill_id, lock=True),
                amount=row.tds_amount,
                paid_on=item.paid_on,
                bank_reference=f"TDS challan {item.challan}",
                paid_to=TAX_OFFICE,
            )
        self._log("tds_deposit", item.id, "recorded", {"tax": {"to": owed}, "bills": {"to": len(rows)}},
                  item.challan)  # fmt: skip
        return await self._saved(item)

    async def undo_deposit(self, item: TdsDeposit, reason: str) -> TdsDeposit:
        self.by.require("finance.write")
        if item.undone_at:
            raise TaxError("It is undone already")
        await self._open(TaxKind.TDS, item.period)
        spending = Spending(self.session, self.by, self.settings)
        rows = await self.session.scalars(select(BillTax).where(BillTax.deposit_id == item.id))
        for row in list(rows.unique()):
            bill = await spending.bill(row.bill_id, lock=True)
            entry = next(
                p for p in bill.payments
                if p.paid_to == TAX_OFFICE and p.undone_at is None
                and p.bank_reference == f"TDS challan {item.challan}"
            )  # fmt: skip
            await spending.undo_payment(bill, entry.id, reason, with_challan=True)
            row.deposit_id = None
        item.undone_at, item.undone_reason = utcnow(), reason
        await free_line(self.session, "tds_deposit", item.id)
        self._log("tds_deposit", item.id, "undone", None, reason)
        return await self._saved(item)

    # -- monthly papers -----------------------------------------------------------------------------------

    async def paper(self, paper_id: int) -> TaxPaper:
        item = await self.session.get(TaxPaper, paper_id)
        if item is None:
            raise LookupError(f"No tax paper {paper_id}")
        return item

    async def prepare(self, kind: TaxKind, period: str) -> TaxPaper:
        """Work the month out again. A paper that is final stays as it is."""
        rules.period(period)
        if period >= rules.period_of(today()):
            raise TaxError("The month is not over yet")
        item = await self.session.scalar(
            select(TaxPaper).where(TaxPaper.kind == kind, TaxPaper.period == period)
        )
        if item and item.state == PaperState.FINAL:
            return item
        if kind == TaxKind.GST:
            await self.match_portal()
            content = await self._gst(period)
        else:
            content = await self._tds(period)
        content = json_safe(content)
        if item is None:
            item = TaxPaper(kind=kind, period=period, content=content, prepared_by=self.by.name)
            self.session.add(item)
        elif item.content != content:
            item.content = content
            item.prepared_by, item.prepared_at = self.by.name, utcnow()
            await self.approvals.withdraw(
                action=PAPER, subject_type="tax_paper", subject_id=item.id
            )
        return await self._saved(item)

    async def _gst(self, period: str) -> dict[str, Any]:
        first, last = rules.bounds(period)
        invoices = list(
            await self.session.scalars(
                select(SalesInvoice)
                .where(
                    SalesInvoice.issued_on.between(first, last),
                    SalesInvoice.state == InvoiceState.ISSUED,
                )
                .order_by(SalesInvoice.issued_on, SalesInvoice.id)
            )
        )
        entries = list(
            await self.session.scalars(
                select(PortalEntry)
                .where(PortalEntry.period == period)
                .order_by(PortalEntry.dated, PortalEntry.id)
            )
        )
        rows = await self.session.scalars(
            select(BillTax)
            .join(Bill)
            .where(Bill.billed_on <= last, Bill.state != BillState.VOID)
            .order_by(Bill.billed_on, Bill.id)
        )
        taxes = {t.bill_id: t for t in rows.unique()}
        this_month = [t for t in taxes.values() if t.bill.billed_on >= first and t.is_confirmed]
        reverse = [t for t in this_month if t.supply == Supply.REVERSE_CHARGE]

        questions, credits, notes = [], [], []
        if not entries:
            questions.append("No GSTR-2B statement was read for this month")
        for entry in entries:
            name = f"{entry.vendor}, {entry.number}"
            tax = taxes.get(entry.bill_id or 0)
            if entry.kind != "invoice" and entry.state != PortalState.SETTLED:
                notes.append(entry)
                questions.append(f"{name}: a {entry.kind.replace('_', ' ')} to take into account")
            elif entry.state == PortalState.NO_BILL:
                questions.append(f"{name}: on the portal, and no bill is recorded")
            elif entry.state == PortalState.DIFFERS:
                questions.append(f"{name}: {entry.note}")
            elif entry.state == PortalState.MATCHED and tax:
                if not tax.is_confirmed or tax.credit == Credit.UNDECIDED:
                    questions.append(f"{name}: decide whether its credit can be claimed")
                elif tax.credit == Credit.ELIGIBLE and not entry.credit_available:
                    questions.append(f"{name}: the portal says its credit is not available")
                elif tax.credit == Credit.ELIGIBLE and not entry.reverse_charge:
                    credits.append(entry)
        reported = set(
            await self.session.scalars(
                select(PortalEntry.bill_id).where(
                    PortalEntry.period <= period, PortalEntry.bill_id.is_not(None)
                )
            )
        )
        waiting = [
            t for t in taxes.values()
            if t.is_confirmed and t.supply == Supply.TAXED and t.credit == Credit.ELIGIBLE
            and t.bill_id not in reported
        ]  # fmt: skip
        questions += await self._without_details(first, last)
        charged, claimed = _sums(invoices), _sums(credits)
        return {
            "charged": charged,
            "credit": claimed,
            "reverse_charge": _sums(reverse),
            "difference": {h: charged[h] - claimed[h] for h in HEADS},
            "invoices": [
                {"number": i.number, "on": i.issued_on, "name": i.customer,
                 "gstin": i.customer_gstin, "place": i.place, "hsn_sac": i.hsn_sac,
                 **{n: getattr(i, n) for n in ("taxable", *HEADS)}}
                for i in invoices
            ],
            "credits": [
                {"number": e.number, "on": e.dated, "name": e.vendor, "gstin": e.gstin,
                 "bill_id": e.bill_id, **{n: getattr(e, n) for n in ("taxable", *HEADS)}}
                for e in credits
            ],
            "reverse": [_bill_row(t) for t in reverse],
            "not_reported_yet": [_bill_row(t) for t in waiting],
            "questions": questions,
            "note": NOTE,
        }  # fmt: skip

    async def _without_details(self, first: date, last: date) -> list[str]:
        rows = await self.session.scalars(
            select(Bill)
            .outerjoin(BillTax, BillTax.bill_id == Bill.id)
            .where(
                Bill.billed_on.between(first, last),
                Bill.state != BillState.VOID,
                or_(BillTax.bill_id.is_(None), BillTax.is_confirmed.is_(False)),
            )
            .order_by(Bill.id)
        )
        return [f"{b.vendor}, {b.number}: its tax details are not confirmed" for b in rows.unique()]

    async def _tds(self, period: str) -> dict[str, Any]:
        first, last = rules.bounds(period)
        rows = await self.session.scalars(
            select(BillTax)
            .join(Bill)
            .where(
                BillTax.is_confirmed.is_(True),
                Bill.state != BillState.VOID,
                or_(BillTax.tds_on.between(first, last), Bill.billed_on.between(first, last)),
            )
            .order_by(BillTax.tds_on, BillTax.bill_id)
        )
        rows = list(rows.unique())
        kept = [t for t in rows if t.tds == Deduct.DEDUCT and first <= t.tds_on <= last]
        by_code: dict[str, dict[str, Decimal]] = defaultdict(lambda: {"base": ZERO, "tax": ZERO})
        for t in kept:
            by_code[t.rate.code]["base"] += t.tds_base
            by_code[t.rate.code]["tax"] += t.tds_amount
        questions = await self._without_details(first, last)
        for t in rows:
            name = f"{t.bill.vendor}, {t.bill.number}"
            if t.tds == Deduct.UNDECIDED:
                questions.append(f"{name}: decide whether TDS is deducted")
            year = await self.year_so_far(t) if t.tds == Deduct.NOT_NEEDED else None
            if year and year["over"]:
                where = " and ".join(year["over"])
                questions.append(f"{name}: over the limit of {t.rate.code} for {where}")
            if t in kept and not t.vendor_gstin:
                questions.append(f"{name}: no GSTIN, so the accountant needs the vendor's PAN")
        return {
            "deducted": sum((t.tds_amount for t in kept), ZERO),
            "deposited": sum((t.tds_amount for t in kept if t.deposit_id), ZERO),
            "by_code": dict(by_code),
            "bills": [_tds_row(t) for t in kept],
            "questions": questions,
            "note": NOTE,
        }

    async def request_close(self, item: TaxPaper) -> ApprovalRequest:
        if item.state == PaperState.FINAL:
            raise TaxError("This paper is final already")
        item = await self.prepare(item.kind, item.period)
        count = len(item.content["questions"])
        open_ = f", with {count} open question{'s' if count > 1 else ''}" if count else ""
        return await self.approvals.request(
            action=PAPER,
            permission=APPROVE,
            subject_type="tax_paper",
            subject_id=item.id,
            content=item.content,
            summary=f"{item.kind.value.upper()} paper of {item.period}{open_}",
            by=self.by,
        )

    async def close(self, item: TaxPaper) -> TaxPaper:
        """Fix the paper the accountant approved, and put it with the filing."""
        if item.state == PaperState.FINAL:
            raise TaxError("This paper is final already")
        # Something may have changed since it was approved.
        item = await self.prepare(item.kind, item.period)
        request = await self.approvals.consume(
            action=PAPER, subject_type="tax_paper", subject_id=item.id, content=item.content
        )
        approver = next(d.decided_by for d in request.decisions if d.approved)
        item.state, item.closed_by, item.closed_at = PaperState.FINAL, approver, utcnow()
        self._log("tax_paper", item.id, "closed", {"approved_by": {"to": approver}})
        await self._saved(item)
        await self._to_filing(item)
        return item

    async def _to_filing(self, item: TaxPaper) -> None:
        profile = await self.profile()
        wanted = profile and getattr(profile, f"{item.kind.value}_obligation_id")
        if not wanted:
            return
        register = Register(self.session, self.by)
        obligation = await register.obligation(wanted)
        _, last = rules.bounds(item.period)
        filing = min(
            (f for f in obligation.filings if f.state == FilingState.OPEN and f.due_on > last),
            key=lambda f: f.due_on,
            default=None,
        )
        if filing and (filing.due_on - last).days <= 100:
            name = f"{item.kind.value}-{item.period}.csv"
            await register.attach(
                obligation,
                title=f"{item.kind.value.upper()} working paper of {item.period}",
                kind=EvidenceKind.SUPPORTING,
                filing_id=filing.id,
                filename=name,
                content=paper_csv(item).encode("utf-8-sig"),
            )

    async def close_approved(self) -> int:
        """Papers whose approval came in, and did not change since."""
        rows = await self.session.scalars(
            select(TaxPaper)
            .join(
                ApprovalRequest,
                (ApprovalRequest.subject_type == "tax_paper")
                & (
                    ApprovalRequest.subject_id == cast(TaxPaper.id, ApprovalRequest.subject_id.type)
                ),
            )
            .where(
                TaxPaper.state == PaperState.DRAFT,
                ApprovalRequest.action == PAPER,
                ApprovalRequest.state == "approved",
            )
        )
        count = 0
        for item in list(rows.unique()):
            before = item.content
            if (await self.prepare(item.kind, item.period)).content == before:
                await self.close(item)
                count += 1
        return count

    async def reopen(self, item: TaxPaper, reason: str) -> TaxPaper:
        self.by.require(APPROVE)
        if item.state != PaperState.FINAL:
            raise TaxError("This paper is not final")
        item.state, item.closed_by, item.closed_at = PaperState.DRAFT, None, None
        self._log("tax_paper", item.id, "reopened", None, reason)
        return await self._saved(item)


def _difference(entry: PortalEntry, tax: BillTax) -> str | None:
    found = []
    pairs = [("taxable value", entry.taxable, tax.taxable),
             ("GST", entry.cgst + entry.sgst + entry.igst + entry.cess, tax.gst)]  # fmt: skip
    for name, theirs, ours in pairs:
        if abs(theirs - ours) > ROUNDING:
            found.append(f"{name} is {theirs:,.2f} on the portal and {ours:,.2f} here")
    if entry.dated != tax.bill.billed_on:
        found.append(f"dated {entry.dated} on the portal and {tax.bill.billed_on} here")
    if entry.reverse_charge != (tax.supply == Supply.REVERSE_CHARGE):
        found.append("reverse charge is marked differently")
    return ("; ".join(found) or None) and "; ".join(found)[:500]


def _bill_row(t: BillTax) -> dict[str, Any]:
    return {"number": t.bill.number, "on": t.bill.billed_on, "name": t.bill.vendor,
            "gstin": t.vendor_gstin, "bill_id": t.bill_id,
            **{n: getattr(t, n) for n in ("taxable", *HEADS)}}  # fmt: skip


def _tds_row(t: BillTax) -> dict[str, Any]:
    done = t.deposit
    return {"bill_id": t.bill_id, "number": t.bill.number, "name": t.bill.vendor,
            "gstin": t.vendor_gstin, "code": t.rate.code, "on": t.tds_on, "base": t.tds_base,
            "percent": t.tds_percent, "tax": t.tds_amount, "challan": done.challan if done else None,
            "bsr_code": done.bsr_code if done else None,
            "deposited_on": done.paid_on if done else None}  # fmt: skip


# -- files for the accountant ------------------------------------------------------------


def _csv(rows: Iterable[Iterable[Any]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerows([safe_cell(c) for c in row] for row in rows)
    return out.getvalue()


def paper_csv(item: TaxPaper) -> str:
    content = item.content
    rows: list[list[Any]] = [[f"{item.kind.value.upper()} working paper", item.period], [NOTE], []]
    if item.kind == TaxKind.GST:
        rows.append(["", "Taxable", "CGST", "SGST", "IGST", "Cess"])
        for key, name in (("charged", "Charged on sales"), ("credit", "Credit found on the portal"),
                          ("reverse_charge", "Owed under reverse charge"),
                          ("difference", "Charged less credit")):  # fmt: skip
            part = content[key]
            rows.append([name, part.get("taxable", ""), *(part[h] for h in HEADS)])
        for key, name in (("invoices", "Invoices issued"), ("credits", "Credits"),
                          ("reverse", "Reverse charge"),
                          ("not_reported_yet", "Eligible, and not on the portal yet")):  # fmt: skip
            rows += [[], [name], ["Date", "Number", "Name", "GSTIN", "Taxable", "CGST", "SGST",
                                  "IGST", "Cess"]]  # fmt: skip
            rows += [
                [r["on"], r["number"], r["name"], r["gstin"], r["taxable"], *(r[h] for h in HEADS)]
                for r in content[key]
            ]
    else:
        rows += [
            ["Deducted", content["deducted"]],
            ["Paid to the tax office", content["deposited"]],
        ]
        rows += [[], _TDS_HEAD] + [_tds_cells(r) for r in content["bills"]]
    rows += [[], ["Open questions"]] + [[q] for q in content["questions"]]
    return _csv(rows)


_TDS_HEAD = ["Vendor", "GSTIN", "PAN, from the GSTIN", "Bill", "Section or code", "Deducted on",
             "Base", "Percent", "TDS", "Challan", "BSR code", "Paid on"]  # fmt: skip


def _tds_cells(r: dict[str, Any]) -> list[Any]:
    # Characters 3 to 12 of a GSTIN are the holder's PAN.
    pan = r["gstin"][2:12] if r["gstin"] else ""
    return [r["name"], r["gstin"], pan, r["number"], r["code"], r["on"], r["base"], r["percent"],
            r["tax"], r["challan"], r["bsr_code"], r["deposited_on"]]  # fmt: skip


async def tds_csv(session: AsyncSession, on: date) -> str:
    """Everything deducted in the quarter of the financial year that holds a day."""
    first, last = rules.quarter(on)
    rows = await session.scalars(
        select(BillTax)
        .join(Bill)
        .where(
            BillTax.is_confirmed.is_(True),
            BillTax.tds == Deduct.DEDUCT,
            BillTax.tds_on.between(first, last),
            Bill.state != BillState.VOID,
        )
        .order_by(BillTax.tds_on, BillTax.bill_id)
    )
    return _csv([_TDS_HEAD, *(_tds_cells(_tds_row(t)) for t in rows.unique())])


# -- the state of things --------------------------------------------------------------------


async def summary(session: AsyncSession) -> dict[str, Any]:
    """What waits for somebody."""
    unconfirmed = await session.scalar(
        select(func.count(Bill.id))
        .outerjoin(BillTax, BillTax.bill_id == Bill.id)
        .where(
            Bill.state != BillState.VOID,
            or_(BillTax.bill_id.is_(None), BillTax.is_confirmed.is_(False)),
        )
    )
    owed: dict[str, Decimal] = {}
    month = func.to_char(BillTax.tds_on, "YYYY-MM").label("month")
    for period, amount in await session.execute(
        select(month, func.sum(BillTax.tds_amount))
        .join(Bill)
        .where(
            BillTax.is_confirmed.is_(True),
            BillTax.tds == Deduct.DEDUCT,
            BillTax.deposit_id.is_(None),
            Bill.state != BillState.VOID,
        )
        .group_by(month)
        .order_by(month)
    ):
        owed[period] = amount
    entries = dict(
        (
            await session.execute(
                select(PortalEntry.state, func.count()).group_by(PortalEntry.state)
            )
        ).all()
    )
    invoices = await unpaid_invoices(session)
    return {
        "bills_to_confirm": unconfirmed,
        "tds_to_pay": owed,
        "portal": {s.value: entries.get(s, 0) for s in PortalState},
        "customers_owe": sum((i.left for i in invoices), ZERO),
        "invoices_late": sum(1 for i in invoices if i.due_on and i.due_on < today()),
        "rates_to_confirm": await session.scalar(
            select(func.count(TaxRate.id)).where(TaxRate.confirmed_at.is_(None))
        ),
    }


async def unpaid_invoices(session: AsyncSession) -> list[SalesInvoice]:
    settled = (
        select(func.coalesce(func.sum(InvoiceReceipt.amount + InvoiceReceipt.withheld), 0))
        .where(InvoiceReceipt.invoice_id == SalesInvoice.id, InvoiceReceipt.undone_at.is_(None))
        .correlate(SalesInvoice)
        .scalar_subquery()
    )
    owed = SalesInvoice.taxable + SalesInvoice.cgst + SalesInvoice.sgst + SalesInvoice.igst
    rows = await session.scalars(
        select(SalesInvoice)
        .where(SalesInvoice.state == InvoiceState.ISSUED, owed + SalesInvoice.cess > settled)
        .order_by(func.coalesce(SalesInvoice.due_on, SalesInvoice.issued_on), SalesInvoice.id)
    )
    return list(rows)


async def daily(session: AsyncSession, settings: Settings) -> dict[str, Any]:
    """Suggest tax details, work out last month again, and finish what was approved."""
    desk = TaxDesk(session, PREPARER, settings)
    counts: dict[str, Any] = {"suggested": await desk.suggest_all()}
    counts |= await desk.match_portal()
    counts["closed"] = await desk.close_approved()
    profile = await desk.profile()
    counts["papers"] = 0
    if profile is None:
        return counts
    last = rules.before(today())
    kinds = [TaxKind.GST] if profile.gstin and _registered(profile, last) else []
    kinds += [TaxKind.TDS] if profile.tan else []
    for kind in kinds:
        await desk.prepare(kind, last)
        counts["papers"] += 1
    return counts


def _registered(profile: TaxProfile, period: str) -> bool:
    return profile.gst_from is None or rules.period_of(profile.gst_from) <= period
