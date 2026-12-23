"""Proposals, quotations and the orders that follow them."""

from __future__ import annotations

import io
import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from xml.sax.saxutils import escape

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.approvals import ApprovalService
from src.core.audit import record
from src.core.identity import Principal
from src.core.models import ApprovalRequest
from src.database.types import utcnow
from src.sales.enums import (
    AccountKind,
    ActivityKind,
    DocumentKind,
    DocumentState,
    OpportunityStage,
    OrderState,
)
from src.sales.errors import SalesError
from src.sales.models import (
    CustomerOrder,
    Product,
    SalesDocument,
    SalesDocumentLine,
    SalesOpportunity,
)
from src.sales.pipeline import Pipeline

ISSUE_ACTION = "sales_document.issue"
CENT = Decimal("0.01")

#: Wording that commits the company to something. Flagged for the approver.
_PROMISE_RE = re.compile(
    r"\b(guarant\w+|certified|certification|compliant|warrant\w*|assur\w+|zero[- ]\w+|100\s?%)",
    re.IGNORECASE,
)

#: Kinds that quote a price and so need lines and a validity date.
PRICED = {DocumentKind.QUOTATION, DocumentKind.COMMERCIAL_PROPOSAL}


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def price_line(
    quantity: Decimal, unit_price: Decimal, discount: Decimal, tax_rate: Decimal | None
) -> tuple[Decimal, Decimal]:
    """Net and tax for a line, each rounded to the paisa."""
    net = money(quantity * unit_price * (100 - discount) / 100)
    return net, money(net * (tax_rate or 0) / 100)


def content_of(document: SalesDocument) -> dict[str, Any]:
    """Everything the customer would see. An approval is bound to this."""
    return {
        **{
            name: getattr(document, name)
            for name in (
                "number", "kind", "title", "scope", "exclusions", "payment_terms",
                "delivery_estimate", "valid_until", "currency", "net_total", "tax_total",
                "grand_total",
            )
        },
        "lines": [
            {
                name: getattr(line, name)
                for name in (
                    "position", "product_id", "description", "quantity", "unit", "unit_price",
                    "discount_percent", "tax_rate", "net_amount", "tax_amount",
                )
            }
            for line in document.lines
        ],
        "claims": claims_of(document),
    }  # fmt: skip


def claims_of(document: SalesDocument) -> list[str]:
    """Verified statements about the products quoted. Unverified ones are left out."""
    products = {line.product_id: line.product for line in document.lines}
    return [c.statement for p in products.values() for c in p.claims if c.verified_at]


def promises_in(document: SalesDocument) -> list[str]:
    text = " ".join(
        filter(
            None,
            [
                document.title,
                document.scope,
                document.delivery_estimate,
                document.payment_terms,
                *(line.description for line in document.lines),
            ],
        )
    )
    return sorted({m.group(0).lower() for m in _PROMISE_RE.finditer(text)})


def below_floor(document: SalesDocument) -> list[str]:
    return [
        line.product.sku
        for line in document.lines
        if line.product.floor_price is not None
        and line.net_amount < money(line.product.floor_price * line.quantity)
    ]


class DocumentService:
    def __init__(self, session: AsyncSession, by: Principal):
        self.session = session
        self.by = by

    async def _next_number(self, kind: DocumentKind) -> str:
        # Serialises numbering, so two people drafting at once cannot collide.
        await self.session.execute(select(func.pg_advisory_xact_lock(7_214_530_119)))
        letter = "Q" if kind == DocumentKind.QUOTATION else "P"
        prefix = f"{letter}-{date.today().year}-"
        latest = await self.session.scalar(
            select(func.max(SalesDocument.number)).where(SalesDocument.number.like(f"{prefix}%"))
        )
        return f"{prefix}{int(latest.rsplit('-', 1)[1]) + 1 if latest else 1:05d}"

    async def draft(
        self,
        opportunity: SalesOpportunity,
        *,
        kind: DocumentKind,
        lines: list[dict],
        revises: SalesDocument | None = None,
        **values: Any,
    ) -> SalesDocument:
        document = SalesDocument(
            number=await self._next_number(kind),
            kind=kind,
            opportunity=opportunity,
            currency=opportunity.currency,
            created_by=self.by.name,
            revises_id=revises.id if revises else None,
            lines=[],
            **values,
        )
        self.session.add(document)
        await self._price(document, lines)
        await self.session.flush()
        record(
            self.session, self.by, "document.drafted", "sales_document", document.id,
            {"number": {"to": document.number}, "total": {"to": document.grand_total}},
        )  # fmt: skip
        return document

    async def revise(self, document: SalesDocument, *, lines=None, **values) -> SalesDocument:
        """Change an unissued document. Any approval it had no longer matches."""
        if document.state not in (DocumentState.DRAFT, DocumentState.PENDING_APPROVAL):
            raise SalesError(f"{document.number} is {document.state}; make a new version instead")
        for name, value in values.items():
            setattr(document, name, value)
        if lines is not None:
            document.lines.clear()
            await self.session.flush()
            await self._price(document, lines)
        document.state = DocumentState.DRAFT
        await self.session.flush()
        record(
            self.session, self.by, "document.revised", "sales_document", document.id,
            {"total": {"to": document.grand_total}},
        )  # fmt: skip
        return document

    async def _price(self, document: SalesDocument, lines: list[dict]) -> None:
        for position, line in enumerate(lines, start=1):
            product = await self.session.get(Product, line["product_id"])
            if product is None or not product.is_active:
                raise SalesError(f"Line {position}: no such active product")
            if product.currency != document.currency:
                raise SalesError(
                    f"Line {position}: {product.sku} is priced in {product.currency}, "
                    f"the document is in {document.currency}"
                )
            price = line.get("unit_price")
            price = product.list_price if price is None else price
            if price is None:
                raise SalesError(f"Line {position}: {product.sku} has no list price; give a price")
            discount = line.get("discount_percent") or Decimal(0)
            net, tax = price_line(line["quantity"], price, discount, product.tax_rate)
            document.lines.append(
                SalesDocumentLine(
                    position=position,
                    product=product,
                    description=line.get("description") or product.name,
                    quantity=line["quantity"],
                    unit=product.unit,
                    unit_price=price,
                    discount_percent=discount,
                    tax_rate=product.tax_rate,
                    net_amount=net,
                    tax_amount=tax,
                )
            )
        document.net_total = sum((x.net_amount for x in document.lines), Decimal(0))
        document.tax_total = sum((x.tax_amount for x in document.lines), Decimal(0))
        document.grand_total = document.net_total + document.tax_total

    async def request_issue(self, document: SalesDocument) -> ApprovalRequest:
        if document.state not in (DocumentState.DRAFT, DocumentState.PENDING_APPROVAL):
            raise SalesError(f"{document.number} is already {document.state}")
        if document.kind in PRICED and not document.lines:
            raise SalesError("A quotation needs at least one line")
        if document.lines and document.valid_until is None:
            raise SalesError("Set how long the prices are valid")
        if document.valid_until and document.valid_until < date.today():
            raise SalesError("The validity date has passed")
        untaxed = [x.product.sku for x in document.lines if x.tax_rate is None]
        if untaxed:
            raise SalesError(f"No confirmed tax rate for {', '.join(untaxed)}")
        await self.session.refresh(document)
        notes = []
        if low := below_floor(document):
            notes.append(f"BELOW FLOOR PRICE: {', '.join(low)}")
        if promises := promises_in(document):
            notes.append(f"check these commitments: {', '.join(promises)}")
        request = await ApprovalService(self.session).request(
            action=ISSUE_ACTION,
            permission="sales.approve",
            subject_type="sales_document",
            subject_id=document.id,
            content=content_of(document),
            summary=f"Issue {document.number} to {document.opportunity.account.name}"
            + (f" [{'; '.join(notes)}]" if notes else ""),
            by=self.by,
            amount=document.grand_total,
            currency=document.currency,
        )
        document.state = DocumentState.PENDING_APPROVAL
        await self.session.flush()
        return request

    async def issue(self, document: SalesDocument) -> SalesDocument:
        """Mark as issued, spending an approval of exactly this content."""
        await self.session.refresh(document)
        if document.state != DocumentState.PENDING_APPROVAL:
            raise SalesError(f"{document.number} is {document.state}, not awaiting issue")
        await ApprovalService(self.session).consume(
            action=ISSUE_ACTION,
            subject_type="sales_document",
            subject_id=document.id,
            content=content_of(document),
        )
        document.state = DocumentState.ISSUED
        document.issued_at = utcnow()
        if document.revises_id:
            previous = await self.session.get(SalesDocument, document.revises_id)
            if previous.state == DocumentState.ISSUED:
                previous.state = DocumentState.SUPERSEDED
        self._note(document, f"Issued {document.number}")
        await self.session.flush()
        return document

    async def respond(
        self, document: SalesDocument, *, accepted: bool, evidence: str
    ) -> SalesDocument:
        """Record the customer's answer, and how it is known."""
        if document.state != DocumentState.ISSUED:
            raise SalesError(f"{document.number} is {document.state}, not issued")
        if not evidence.strip():
            raise SalesError("Say how the customer answered, and where that is filed")
        document.state = DocumentState.ACCEPTED if accepted else DocumentState.DECLINED
        verb = "accepted" if accepted else "declined"
        self._note(document, f"Customer {verb} {document.number}: {evidence}")
        await self.session.flush()
        return document

    async def record_order(self, document: SalesDocument, **values: Any) -> CustomerOrder:
        """Record the customer's purchase order. This is what wins the opportunity."""
        if document.state != DocumentState.ACCEPTED:
            raise SalesError(f"{document.number} is {document.state}; record its acceptance first")
        if not document.lines:
            raise SalesError(f"{document.number} has no priced lines to order")
        amount = values.pop("amount")
        if amount != document.grand_total:
            raise SalesError(
                f"The purchase order is for {amount} but {document.number} totals "
                f"{document.grand_total}. Issue a revised document that matches."
            )
        opportunity = document.opportunity
        if opportunity.stage == OpportunityStage.WON:
            raise SalesError("This opportunity already has its order")
        order = CustomerOrder(
            account=opportunity.account,
            opportunity_id=opportunity.id,
            document=document,
            amount=amount,
            currency=document.currency,
            **values,
        )
        self.session.add(order)
        opportunity.stage = OpportunityStage.WON
        opportunity.probability = 100
        opportunity.closed_on = date.today()
        if opportunity.account.kind == AccountKind.PROSPECT:
            opportunity.account.kind = AccountKind.CUSTOMER
        await self.session.flush()
        self._note(document, f"Purchase order {order.po_number} received")
        record(
            self.session, self.by, "order.recorded", "customer_order", order.id,
            {"po_number": {"to": order.po_number}, "amount": {"to": amount}},
        )  # fmt: skip
        return order

    async def advance_order(
        self, order: CustomerOrder, state: OrderState, note: str | None = None
    ) -> CustomerOrder:
        moves = {
            OrderState.RECORDED: {OrderState.CONFIRMED, OrderState.CANCELLED},
            OrderState.CONFIRMED: {OrderState.DELIVERED, OrderState.CANCELLED},
            OrderState.DELIVERED: {OrderState.ACCEPTED},
        }
        if state not in moves.get(order.state, set()):
            raise SalesError(f"A {order.state.value} order cannot become {state.value}")
        if state in (OrderState.ACCEPTED, OrderState.CANCELLED) and not (note or "").strip():
            raise SalesError("Record the evidence or the reason")
        before, order.state = order.state, state
        if state == OrderState.ACCEPTED:
            order.acceptance_evidence = note
        record(
            self.session, self.by, "order.state", "customer_order", order.id,
            {"state": {"from": before, "to": state}}, note,
        )  # fmt: skip
        await self.session.flush()
        return order

    def _note(self, document: SalesDocument, text: str) -> None:
        Pipeline(self.session, self.by).log(
            document.opportunity.account_id,
            ActivityKind.DOCUMENT,
            text,
            opportunity_id=document.opportunity_id,
        )
        record(
            self.session, self.by, f"document.{document.state.value}", "sales_document",
            document.id, reason=text,
        )  # fmt: skip


def render_pdf(document: SalesDocument, company: str) -> bytes:
    """The document as a PDF. Anything not issued is marked as a draft."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    styles = getSampleStyleSheet()
    normal, heading = styles["BodyText"], styles["Heading3"]
    issued = document.state not in (DocumentState.DRAFT, DocumentState.PENDING_APPROVAL)

    def para(text: str, style=normal):
        # Escaped: reportlab reads its own markup in paragraph text.
        return Paragraph(escape(text).replace("\n", "<br/>"), style)

    kind = document.kind.value.replace("_", " ").capitalize()
    story = [
        para(company, styles["Title"]),
        para(f"{kind} {document.number}", styles["Heading2"]),
        para(document.title),
        para(f"For: {document.opportunity.account.name}"),
        para(f"Issued: {document.issued_at:%d %B %Y}" if document.issued_at else "Not issued"),
    ]
    if document.valid_until:
        story.append(para(f"Prices valid until {document.valid_until:%d %B %Y}"))
    if document.scope:
        story += [para("Scope", heading), para(document.scope)]
    if document.lines:
        rows = [["#", "Description", "Qty", "Unit price", "Disc. %", "Tax %", "Net"]]
        for line in document.lines:
            rows.append(
                [
                    line.position,
                    para(line.description),
                    f"{line.quantity.normalize():f} {line.unit}",
                    f"{line.unit_price:,.2f}",
                    f"{line.discount_percent.normalize():f}",
                    "to confirm" if line.tax_rate is None else f"{line.tax_rate.normalize():f}",
                    f"{line.net_amount:,.2f}",
                ]
            )
        for label, value in (
            ("Net", document.net_total),
            ("Tax", document.tax_total),
            (f"Total {document.currency}", document.grand_total),
        ):
            rows.append(["", "", "", "", "", label, f"{value:,.2f}"])
        table = Table(
            rows, colWidths=[8 * mm, 62 * mm, 22 * mm, 26 * mm, 15 * mm, 22 * mm, 27 * mm]
        )
        table.setStyle(
            TableStyle(
                [
                    ("GRID", (0, 0), (-1, -4), 0.4, colors.grey),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                    ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
                    ("FONTNAME", (-2, -1), (-1, -1), "Helvetica-Bold"),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("FONTSIZE", (0, 0), (-1, -1), 9),
                ]
            )
        )
        story += [Spacer(1, 6 * mm), table]
    if claims := claims_of(document):
        story.append(para("Product details", heading))
        story += [para(f"- {c}") for c in claims]
    for label, text in (
        ("Delivery (estimate, not a commitment)", document.delivery_estimate),
        ("Payment terms", document.payment_terms),
        ("Not included", document.exclusions),
    ):
        if text:
            story += [para(label, heading), para(text)]

    def mark(canvas, _doc):
        if not issued:
            canvas.saveState()
            canvas.setFont("Helvetica-Bold", 40)
            canvas.setFillColor(colors.Color(0.8, 0.1, 0.1, alpha=0.25))
            canvas.translate(105 * mm, 148 * mm)
            canvas.rotate(45)
            canvas.drawCentredString(0, 0, "DRAFT - NOT AN OFFER")
            canvas.restoreState()

    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=A4, title=document.number, author=company).build(
        story, onFirstPage=mark, onLaterPages=mark
    )
    return buffer.getvalue()
