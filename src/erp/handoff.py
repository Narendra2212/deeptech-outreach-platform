"""Turning a confirmed customer order into ERPNext documents.

Every document carries a reference to the platform record it came from, in a
unique field. Creating one twice is therefore impossible, whether the repeat
comes from a double click, a retry or a lost reply.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import ROUND_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.audit import record
from src.core.identity import Principal
from src.erp.client import ErpClient, ErpError, ErpUnavailableError
from src.erp.controlled import UNCLASSIFIED_TAX
from src.erp.models import ErpLink
from src.sales.enums import AccountKind, OrderState
from src.sales.errors import SalesError
from src.sales.models import CustomerOrder, Product, SalesAccount

CENT = Decimal("0.01")

#: The field that shows a document found by its reference is the right one. Record
#: ids can be issued again after a database is restored from an older backup.
_IDENTIFYING = {
    "Customer": "customer_name",
    "Item": "item_code",
    "Sales Order": "po_no",
    "Project": "project_name",
}


class Handoff:
    def __init__(self, session: AsyncSession, erp: ErpClient, by: Principal, company: str):
        self.session = session
        self.erp = erp
        self.by = by
        self.company = company

    async def link(self, entity: str, entity_id: Any, doctype: str) -> str | None:
        return await self.session.scalar(
            select(ErpLink.docname).where(
                ErpLink.entity_type == entity,
                ErpLink.entity_id == str(entity_id),
                ErpLink.doctype == doctype,
            )
        )

    async def ensure(
        self,
        entity: str,
        entity_id: Any,
        doctype: str,
        values: dict[str, Any],
        reference: str | None = None,
    ) -> str:
        """The ERPNext document for a record, created if it does not exist yet."""
        known = await self.link(entity, entity_id, doctype)
        if known:
            return known
        reference = reference or f"{entity}:{entity_id}"
        identity = _IDENTIFYING.get(doctype)

        async def find() -> str | None:
            rows = await self.erp.list(
                doctype,
                fields=["name", *([identity] if identity else [])],
                filters=[["aerora_ref", "=", reference]],
                limit=1,
            )
            if not rows:
                return None
            if identity and rows[0][identity] != values[identity]:
                raise ErpError(
                    f"{doctype} {rows[0]['name']} in ERPNext carries the reference {reference} "
                    f"but is for {rows[0][identity]}, not {values[identity]}. Was one of the two "
                    "databases restored from a backup? Nothing was linked."
                )
            return rows[0]["name"]

        name = await find()
        if name is None:
            try:
                name = (await self.erp.insert(doctype, {**values, "aerora_ref": reference}))["name"]
            except (ErpUnavailableError, ErpError):
                # It may have been created before the reply was lost, or by a
                # request running alongside this one.
                name = await find()
                if name is None:
                    raise
        # Another request may have linked the same document a moment ago.
        await self.session.execute(
            insert(ErpLink)
            .values(entity_type=entity, entity_id=str(entity_id), doctype=doctype, docname=name)
            .on_conflict_do_nothing()
        )
        if await self.link(entity, entity_id, doctype) != name:
            raise ErpError(f"{doctype} {name} is already linked to a different record")
        record(self.session, self.by, "erp.linked", entity, entity_id, {doctype: {"to": name}})
        return name

    async def customer(self, account: SalesAccount) -> str:
        return await self.ensure(
            "sales_account",
            account.id,
            "Customer",
            {
                "customer_name": account.name,
                "customer_type": "Company",
                "customer_group": (
                    "Government" if account.kind == AccountKind.PUBLIC_BUYER else "Commercial"
                ),
                "territory": "All Territories",
            },
        )

    async def item(self, product: Product) -> str:
        return await self.ensure(
            "sales_product",
            product.id,
            "Item",
            {
                "item_code": product.sku,
                "item_name": product.name[:140],
                "description": product.description or product.name,
                "item_group": "Services" if product.is_service else "Products",
                "stock_uom": product.unit,
                "is_stock_item": 0 if product.is_service else 1,
            },
        )

    async def order(self, order: CustomerOrder) -> dict[str, str]:
        """Draft the Sales Order and open its project."""
        if order.state != OrderState.CONFIRMED:
            raise SalesError("Confirm the order first")
        document = order.document
        abbr = (await self.erp.get("Company", self.company))["abbr"]
        customer = await self.customer(order.account)
        items, gross = [], Decimal(0)
        for line in document.lines:
            # ERPNext keeps rates to the paisa. Rounding up and taking the
            # difference off the total keeps the order equal to the quotation.
            rate = (line.unit_price * (100 - line.discount_percent) / 100).quantize(
                CENT, rounding=ROUND_UP
            )
            gross += (rate * line.quantity).quantize(CENT, rounding=ROUND_UP)
            items.append(
                {
                    "item_code": await self.item(line.product),
                    "description": line.description,
                    "qty": str(line.quantity),
                    "rate": str(rate),
                    "warehouse": None if line.product.is_service else f"Stores - {abbr}",
                }
            )
        deliver_by = max(order.deliver_by or date.today() + timedelta(days=30), order.po_date)
        values: dict[str, Any] = {
            "company": self.company,
            "customer": customer,
            "transaction_date": str(min(date.today(), deliver_by)),
            "delivery_date": str(deliver_by),
            "po_no": order.po_number,
            "po_date": str(order.po_date),
            "currency": order.currency,
            "ignore_pricing_rule": 1,
            "disable_rounded_total": 1,
            "items": items,
        }
        if gross != document.net_total:
            values |= {
                "apply_discount_on": "Net Total",
                "discount_amount": str(gross - document.net_total),
            }
        if document.tax_total:
            values["taxes"] = [
                {
                    "charge_type": "Actual",
                    "account_head": f"{UNCLASSIFIED_TAX} - {abbr}",
                    "description": f"GST as quoted in {document.number}, to be classified",
                    "tax_amount": str(document.tax_total),
                }
            ]
        already = await self.link("customer_order", order.id, "Sales Order")
        name = await self.ensure("customer_order", order.id, "Sales Order", values)
        if not already:
            made = Decimal(str((await self.erp.get("Sales Order", name))["grand_total"]))
            if made.quantize(CENT) != order.amount:
                raise SalesError(
                    f"ERPNext totals {name} at {made}, not {order.amount}. Correct it there "
                    "before asking for approval."
                )
        project = await self.ensure(
            "customer_order",
            order.id,
            "Project",
            {
                "project_name": f"{order.account.name[:100]} {order.po_number[:30]}",
                "company": self.company,
                "customer": customer,
                "expected_end_date": str(deliver_by),
            },
        )
        return {"Customer": customer, "Sales Order": name, "Project": project}

    async def plan_supply(self, order: CustomerOrder) -> dict[str, Any]:
        """What the order needs that stock will not cover, and a draft request for it.

        Uses ERPNext's projected quantity, which already counts stock on hand,
        goods on order and everything else that is promised.
        """
        name = await self.link("customer_order", order.id, "Sales Order")
        if name is None:
            raise SalesError("Send the order to ERPNext first")
        sales_order = await self.erp.get("Sales Order", name)
        if sales_order["docstatus"] != 1:
            raise SalesError(f"{name} has not been submitted, so stock is not reserved for it yet")
        needed: dict[str, Decimal] = {}
        for row in sales_order["items"]:
            outstanding = Decimal(str(row["qty"])) - Decimal(str(row.get("delivered_qty") or 0))
            needed[row["item_code"]] = needed.get(row["item_code"], Decimal(0)) + outstanding

        buy, make = [], []
        for code, quantity in needed.items():
            item = await self.erp.get("Item", code)
            if not item["is_stock_item"]:
                continue
            bins = await self.erp.list(
                "Bin", fields=["projected_qty"], filters=[["item_code", "=", code]], limit=500
            )
            projected = sum((Decimal(str(b["projected_qty"])) for b in bins), Decimal(0))
            short = min(max(-projected, Decimal(0)), quantity)
            if short:
                (make if item.get("default_bom") else buy).append(
                    {"item_code": code, "qty": str(short), "bom": item.get("default_bom")}
                )
        request = await self.link("customer_order", order.id, "Material Request")
        if buy and request is None:
            by_date = sales_order["delivery_date"]
            request = await self.ensure(
                "customer_order",
                order.id,
                "Material Request",
                {
                    "company": self.company,
                    "material_request_type": "Purchase",
                    "schedule_date": by_date,
                    "items": [
                        {
                            "item_code": row["item_code"],
                            "qty": row["qty"],
                            "schedule_date": by_date,
                            "warehouse": next(
                                r["warehouse"]
                                for r in sales_order["items"]
                                if r["item_code"] == row["item_code"]
                            ),
                            "sales_order": name,
                        }
                        for row in buy
                    ],
                },
                reference=f"sales_order:{name}",
            )
        return {"to_buy": buy, "to_make": make, "material_request": request}
