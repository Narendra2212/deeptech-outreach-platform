"""One directory over investors and customers.

The two sides keep separate tables, pipelines and permissions, because what may
be said to an investor and to a customer differs. What is common to both, tags,
own fields, saved lists, export and duplicates, is here once.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import delete, func, inspect, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.constants import DispatchStatus, SuppressionScope, SuppressionSource
from src.config.settings import Settings
from src.core.audit import json_safe, record
from src.core.identity import Principal
from src.core.models import WorkItem
from src.crm.models import CrmField, CrmList, CrmSeparate, CrmTag, CrmValue, FieldType, RecordKind
from src.database.models import (
    AgentRun,
    Base,
    FundraisingRound,
    InvestorFirm,
    InvestorPerson,
    InvestorTarget,
    OutreachMessage,
    SendLedger,
)
from src.investors.models import InvestorActivity
from src.investors.outreach import InvestorOutreach
from src.outreach.models import CampaignRecipient
from src.outreach.sending import SendControls
from src.sales.enums import LawfulBasis
from src.sales.models import AccountFinding, SalesAccount, SalesActivity, SalesContact
from src.sales.outreach import SalesOutreach

#: Stands where a text about an erased person was.
GONE = "Removed: this person's data was erased"


class DirectoryError(ValueError):
    """A rule about the directory that was not met."""


@dataclass(frozen=True)
class Kind:
    area: str
    model: Any
    name: str
    email: str | None
    site: str | None
    #: The organisation a person belongs to.
    parent: str | None
    link: str
    columns: tuple[str, ...]
    #: What tasks and the audit trail call it.
    subject: str


KINDS: dict[RecordKind, Kind] = {
    RecordKind.INVESTOR: Kind(
        "fundraising", InvestorFirm, "name", None, "website", None,
        "#/fundraising/investors/{id}",
        ("name", "website", "investor_type", "headquarters", "source_url", "confidence"),
        "investor_firm",
    ),
    RecordKind.INVESTOR_PERSON: Kind(
        "fundraising", InvestorPerson, "full_name", "work_email", None, "firm_id",
        "#/fundraising/investors/{firm_id}",
        ("full_name", "title", "work_email", "city", "linkedin_url", "source_url",
         "lawful_basis"),
        "investor_person",
    ),
    RecordKind.COMPANY: Kind(
        "sales", SalesAccount, "name", None, "domain", None, "#/sales/accounts/{id}",
        ("name", "domain", "kind", "industry", "country", "city", "source_url", "confidence"),
        "sales_account",
    ),
    RecordKind.CONTACT: Kind(
        "sales", SalesContact, "full_name", "email", None, "account_id",
        "#/sales/accounts/{account_id}",
        ("full_name", "title", "department", "email", "phone", "linkedin_url", "source_url",
         "lawful_basis"),
        "sales_contact",
    ),
}  # fmt: skip


def clean_tag(tag: str) -> str:
    tag = " ".join(tag.lower().split())
    if not tag or len(tag) > 60 or "," in tag:
        raise DirectoryError("A tag has 1 to 60 characters and no comma")
    return tag


def clean_value(field: CrmField, value: Any) -> str:
    text = str(value).strip()
    try:
        if field.type == FieldType.NUMBER:
            number = Decimal(text.replace(",", ""))
            if not number.is_finite():
                raise InvalidOperation
            return str(number)
        if field.type == FieldType.DATE:
            return date.fromisoformat(text).isoformat()
    except (InvalidOperation, ValueError):
        raise DirectoryError(f"{field.label} must be a {field.type.value}") from None
    if field.type == FieldType.CHOICE and text not in (field.options or []):
        raise DirectoryError(f"{field.label} must be one of: {', '.join(field.options or [])}")
    if len(text) > 5000:
        raise DirectoryError(f"{field.label} is too long")
    return text


class Directory:
    def __init__(self, session: AsyncSession, by: Principal):
        self.session = session
        self.by = by

    def _kind(self, kind: RecordKind, action: str = "read") -> Kind:
        found = KINDS[kind]
        self.by.require(f"{found.area}.{action}")
        return found

    async def get(self, kind: RecordKind, record_id: int, action: str = "read") -> Any:
        row = await self.session.get(self._kind(kind, action).model, record_id)
        if row is None:
            raise LookupError(f"No {kind.value.replace('_', ' ')} {record_id}")
        return row

    # -- finding -------------------------------------------------------------

    def _query(self, kind: RecordKind, q: str | None, tags: Sequence[str]) -> Any:
        spec = self._kind(kind)
        model = spec.model
        query = select(model)
        if model is SalesAccount:
            query = query.where(SalesAccount.is_archived.is_(False))
        if q:
            looked = [getattr(model, c) for c in (spec.name, spec.email, spec.site) if c]
            query = query.where(or_(*(c.icontains(q, autoescape=True) for c in looked)))
        for tag in tags:
            query = query.where(
                model.id.in_(select(CrmTag.record_id).where(CrmTag.kind == kind, CrmTag.tag == tag))
            )
        return query.order_by(getattr(model, spec.name), model.id)

    async def find(
        self,
        kind: RecordKind,
        q: str | None = None,
        tags: Sequence[str] = (),
        *,
        limit: int | None = 100,
        offset: int = 0,
    ) -> tuple[int, list[dict[str, Any]]]:
        query = self._query(kind, q, tags)
        total = await self.session.scalar(select(func.count()).select_from(query.subquery()))
        rows = list((await self.session.scalars(query.limit(limit).offset(offset))).unique())
        return total or 0, await self._shown(kind, rows)

    async def _shown(self, kind: RecordKind, rows: list[Any]) -> list[dict[str, Any]]:
        spec, ids = KINDS[kind], [r.id for r in rows]
        tags: dict[int, list[str]] = {}
        for tag in await self.session.scalars(
            select(CrmTag)
            .where(CrmTag.kind == kind, CrmTag.record_id.in_(ids))
            .order_by(CrmTag.tag)
        ):
            tags.setdefault(tag.record_id, []).append(tag.tag)
        values: dict[int, dict[int, str]] = {}
        for value in await self.session.scalars(
            select(CrmValue)
            .join(CrmField, CrmField.id == CrmValue.field_id)
            .where(CrmField.kind == kind, CrmValue.record_id.in_(ids))
        ):
            values.setdefault(value.record_id, {})[value.field_id] = value.value
        names: dict[int, str] = {}
        if spec.parent:
            org = InvestorFirm if spec.model is InvestorPerson else SalesAccount
            parents = {getattr(r, spec.parent) for r in rows}
            names = dict(
                (await self.session.execute(select(org.id, org.name).where(org.id.in_(parents))))
                .tuples()
                .all()
            )
        shown = []
        for row in rows:
            keys = {"id": row.id} | (
                {spec.parent: getattr(row, spec.parent)} if spec.parent else {}
            )
            shown.append(
                json_safe({c: getattr(row, c) for c in spec.columns})
                | {
                    "id": row.id,
                    "label": getattr(row, spec.name),
                    "organisation": names.get(getattr(row, spec.parent)) if spec.parent else None,
                    "tags": tags.get(row.id, []),
                    "values": values.get(row.id, {}),
                    "link": spec.link.format(**keys).removesuffix("/None"),
                }
            )
        return shown

    async def tags(self, kind: RecordKind) -> list[tuple[str, int]]:
        self._kind(kind)
        rows = await self.session.execute(
            select(CrmTag.tag, func.count())
            .where(CrmTag.kind == kind)
            .group_by(CrmTag.tag)
            .order_by(CrmTag.tag)
        )
        return list(rows.tuples())

    # -- tags and own fields -------------------------------------------------

    async def set_tags(self, kind: RecordKind, record_id: int, tags: list[str]) -> list[str]:
        await self.get(kind, record_id, "write")
        wanted = sorted({clean_tag(t) for t in tags})
        held = {
            t.tag: t
            for t in await self.session.scalars(
                select(CrmTag).where(CrmTag.kind == kind, CrmTag.record_id == record_id)
            )
        }
        for tag, row in held.items():
            if tag not in wanted:
                await self.session.delete(row)
        self.session.add_all(
            CrmTag(kind=kind, record_id=record_id, tag=t) for t in wanted if t not in held
        )
        if wanted != sorted(held):
            self._log(kind, record_id, "tagged", {"tags": {"from": sorted(held), "to": wanted}})
        await self.session.flush()
        return wanted

    async def fields(self, kind: RecordKind, *, hidden: bool = False) -> list[CrmField]:
        self._kind(kind)
        query = select(CrmField).where(CrmField.kind == kind)
        if not hidden:
            query = query.where(CrmField.is_active.is_(True))
        return list(await self.session.scalars(query.order_by(CrmField.id)))

    async def add_field(
        self, kind: RecordKind, label: str, type_: FieldType, options: list[str] | None
    ) -> CrmField:
        self._kind(kind, "write")
        options = [o.strip() for o in options or [] if o.strip()]
        if (type_ == FieldType.CHOICE) != bool(options):
            raise DirectoryError("Give the options for a choice, and for nothing else")
        field = CrmField(kind=kind, label=label.strip(), type=type_, options=options or None)
        self.session.add(field)
        await self.session.flush()
        record(self.session, self.by, "field.added", "crm_field", field.id,
               {"label": {"to": field.label}, "kind": {"to": kind}})  # fmt: skip
        return field

    async def show_field(self, field_id: int, is_active: bool) -> CrmField:
        field = await self.session.get(CrmField, field_id)
        if field is None:
            raise LookupError(f"No field {field_id}")
        self._kind(field.kind, "write")
        field.is_active = is_active
        record(self.session, self.by, "field.changed", "crm_field", field.id,
               {"is_active": {"to": is_active}})  # fmt: skip
        return field

    async def set_values(self, kind: RecordKind, record_id: int, values: dict[int, Any]) -> None:
        """Set own fields. An empty value clears one."""
        await self.get(kind, record_id, "write")
        known = {f.id: f for f in await self.fields(kind)}
        if unknown := values.keys() - known.keys():
            raise DirectoryError(f"No field {min(unknown)} for this kind of record")
        held = {
            v.field_id: v
            for v in await self.session.scalars(
                select(CrmValue).where(
                    CrmValue.record_id == record_id, CrmValue.field_id.in_(values.keys())
                )
            )
        }
        changes = {}
        for field_id, given in values.items():
            row, field = held.get(field_id), known[field_id]
            new = None if given in (None, "") else clean_value(field, given)
            if new == (row.value if row else None):
                continue
            changes[field.label] = {"from": row.value if row else None, "to": new}
            if new is None:
                await self.session.delete(row)
            elif row:
                row.value = new
            else:
                self.session.add(CrmValue(field_id=field_id, record_id=record_id, value=new))
        if changes:
            self._log(kind, record_id, "fields_changed", changes)
        await self.session.flush()

    # -- saved lists ---------------------------------------------------------

    async def lists(self) -> list[CrmList]:
        kinds = [k for k, spec in KINDS.items() if self.by.can(f"{spec.area}.read")]
        rows = await self.session.scalars(
            select(CrmList).where(CrmList.kind.in_(kinds)).order_by(CrmList.name)
        )
        return list(rows)

    async def save_list(
        self, kind: RecordKind, name: str, query: str | None, tags: list[str]
    ) -> CrmList:
        self._kind(kind, "write")
        if not query and not tags:
            raise DirectoryError("Search for something or pick a tag first")
        row = CrmList(kind=kind, name=name.strip(), query=query,
                      tags=[clean_tag(t) for t in tags], created_by=self.by.name)  # fmt: skip
        self.session.add(row)
        await self.session.flush()
        record(self.session, self.by, "list.saved", "crm_list", row.id, {"name": {"to": row.name}})
        return row

    async def drop_list(self, list_id: int) -> None:
        row = await self.session.get(CrmList, list_id)
        if row is None:
            raise LookupError(f"No list {list_id}")
        self._kind(row.kind, "write")
        record(self.session, self.by, "list.removed", "crm_list", row.id,
               {"name": {"from": row.name}})  # fmt: skip
        await self.session.delete(row)

    # -- export --------------------------------------------------------------

    async def export(self, kind: RecordKind, q: str | None, tags: Sequence[str]) -> bytes:
        """The records found, as CSV. Recorded, because it takes personal data out."""
        spec = self._kind(kind, "write")
        total, rows = await self.find(kind, q, tags, limit=None)
        fields = await self.fields(kind)
        text = io.StringIO()
        writer = csv.writer(text)
        extra = ["organisation"] if spec.parent else []
        writer.writerow([*spec.columns, *extra, "tags", *(safe_cell(f.label) for f in fields)])
        for row in rows:
            writer.writerow(
                safe_cell(v)
                for v in [
                    *(row[c] for c in (*spec.columns, *extra)),
                    ", ".join(row["tags"]),
                    *(row["values"].get(f.id) for f in fields),
                ]
            )
        record(self.session, self.by, "directory.exported", kind.value, "all",
               {"rows": {"to": total}, "query": {"to": q}, "tags": {"to": list(tags)}})  # fmt: skip
        return ("\ufeff" + text.getvalue()).encode()

    # -- duplicates ----------------------------------------------------------

    async def duplicates(self, kind: RecordKind) -> list[dict[str, Any]]:
        """Pairs that may be the same, with why. Only a person decides."""
        spec = self._kind(kind)
        model = spec.model
        name = func.lower(model.full_name) if model is SalesContact else model.normalized_name
        columns = [model.id, name]
        columns.append(func.lower(getattr(model, spec.email)) if spec.email else model.id)
        columns.append(getattr(model, spec.parent) if spec.parent else model.id)
        query = select(*columns).order_by(model.id)
        if model is SalesAccount:
            query = query.where(SalesAccount.is_archived.is_(False))
        by_reason: dict[tuple[str, Any], list[int]] = {}
        for row_id, plain, email, parent in await self.session.execute(query):
            if spec.email:
                if email:
                    by_reason.setdefault(("The same address", email), []).append(row_id)
                if parent:
                    key = ("The same name at the same organisation", (plain, parent))
                    by_reason.setdefault(key, []).append(row_id)
            elif plain:
                by_reason.setdefault(("The same name", plain), []).append(row_id)
        separate = {
            (s.first_id, s.second_id)
            for s in await self.session.scalars(select(CrmSeparate).where(CrmSeparate.kind == kind))
        }
        pairs: dict[tuple[int, int], str] = {}
        for (reason, _), ids in by_reason.items():
            for other in ids[1:]:
                if (ids[0], other) not in separate:
                    pairs.setdefault((ids[0], other), reason)
        shown_pairs = list(pairs.items())[:100]
        wanted = {i for pair, _ in shown_pairs for i in pair}
        rows = list(
            (await self.session.scalars(select(model).where(model.id.in_(wanted)))).unique()
        )
        shown = {r["id"]: r for r in await self._shown(kind, rows)}
        return [
            {"reason": reason, "first": shown[a], "second": shown[b]}
            for (a, b), reason in shown_pairs
        ]

    async def keep_apart(self, kind: RecordKind, one: int, other: int) -> None:
        for record_id in (one, other):
            await self.get(kind, record_id, "write")
        first, second = sorted((one, other))
        if first == second:
            raise DirectoryError("Choose two different records")
        self.session.add(
            CrmSeparate(kind=kind, first_id=first, second_id=second, said_by=self.by.name)
        )
        self._log(kind, first, "kept_apart", {"from": {"to": second}})
        await self.session.flush()

    async def merge(self, kind: RecordKind, keep_id: int, gone_id: int, reason: str) -> Any:
        """Move everything from one record to the other, and remove the empty one.

        Nothing is overwritten: the kept record only gains what it lacks. The
        removed one stays readable in the audit trail.
        """
        spec = self._kind(kind, "approve")
        if keep_id == gone_id:
            raise DirectoryError("Choose two different records")
        locked = {
            r.id: r
            for r in await self.session.scalars(
                select(spec.model)
                .where(spec.model.id.in_([keep_id, gone_id]))
                .order_by(spec.model.id)
                .with_for_update(of=spec.model)
            )
        }
        for record_id in (keep_id, gone_id):
            if record_id not in locked:
                raise LookupError(f"No {kind.value.replace('_', ' ')} {record_id}")
        keep, gone = locked[keep_id], locked[gone_id]
        if spec.email:
            self._same_person(spec, keep, gone)
        await self._one_history(spec, keep_id, gone_id)
        columns = [c.key for c in inspect(spec.model).column_attrs]
        lost = {c: getattr(gone, c) for c in columns}
        never = {"id", "created_at", "updated_at", "normalized_name"}
        gained = {
            c: v for c, v in lost.items()
            if c not in never and v not in (None, "") and getattr(keep, c) in (None, "")
        }  # fmt: skip
        if gained.get("parent_id") == keep_id:
            del gained["parent_id"]
        # A bounce belongs to the address it came from.
        if spec.email and spec.email not in gained:
            one, other = ((r or "").lower() for r in (getattr(keep, spec.email), lost[spec.email]))
            if one != other:
                gained.pop("email_invalid_at", None)
        moved = {}
        try:
            async with self.session.begin_nested():
                await self.session.flush()
                for table, column in _pointing_at(spec.model.__table__):
                    done = await self.session.execute(
                        update(table).where(column == gone_id).values({column: keep_id})
                    )
                    if done.rowcount:
                        moved[table.name] = moved.get(table.name, 0) + done.rowcount
                await self._move_extras(kind, spec, keep_id, gone_id)
                await self.session.execute(
                    delete(spec.model.__table__).where(spec.model.__table__.c.id == gone_id)
                )
                if gained:
                    await self.session.execute(
                        update(spec.model.__table__)
                        .where(spec.model.__table__.c.id == keep_id)
                        .values(gained)
                    )
        except IntegrityError as exc:
            where = getattr(getattr(exc.orig, "__cause__", None), "table_name", None) or "records"
            raise DirectoryError(
                f"Both have the same entry in {where.replace('_', ' ')}. Remove one of them there "
                "first, then merge."
            ) from exc
        self.session.expunge(gone)
        self.session.expire_all()
        record(self.session, self.by, f"{spec.subject}.merged", spec.subject, keep_id,
               {"removed": {"from": lost}, "gained": {"to": gained}, "moved": {"to": moved}},
               reason)  # fmt: skip
        await self.session.flush()
        return await self.session.get(spec.model, keep_id)

    async def erase(
        self, kind: RecordKind, record_id: int, reason: str, settings: Settings
    ) -> None:
        """Remove what we hold about one person, at their request or when no longer needed.

        The numbered record stays, without a name, so that counts and approvals
        still add up. Their address stays in two places only: the do-not-contact
        list, so that nobody writes again, and the send record that proves what
        was sent. The audit trail cannot be edited.
        """
        spec = self._kind(kind, "approve")
        if not spec.email:
            raise DirectoryError("Only a person can be erased")
        person = await self.session.get(spec.model, record_id, with_for_update=True)
        if person is None:
            raise LookupError(f"No {kind.value.replace('_', ' ')} {record_id}")
        kinds = SalesOutreach if spec.area == "sales" else InvestorOutreach
        side = kinds(self.session, self.by, settings)
        await side.cancel_unsent(person, "Erased")
        await self.session.flush()
        column = side.message_column
        mine = select(OutreachMessage.id).where(column == record_id)
        moving = await self.session.scalar(
            select(SendLedger.id)
            .where(
                SendLedger.message_id.in_(mine),
                SendLedger.dispatch_status.in_(
                    [DispatchStatus.RESERVED, DispatchStatus.DISPATCHING, DispatchStatus.AMBIGUOUS]
                ),
            )
            .limit(1)
        )
        if moving:
            raise DirectoryError(
                "A message to them is being sent, or it is unclear whether it was. Settle it first."
            )
        address = (getattr(person, spec.email) or "").strip().lower()
        if address:
            await SendControls(self.session).add_suppression(
                scope=SuppressionScope.EMAIL, value=address,
                # Like an opt-out, nobody here can lift it on their behalf.
                reason="Their data was erased", source=SuppressionSource.UNSUBSCRIBE,
            )  # fmt: skip
        if spec.area == "sales":
            blank = ("title", "department", "phone", "linkedin_url", "email")
            timeline, who = SalesActivity, SalesActivity.contact_id
            await self.session.execute(
                delete(AccountFinding).where(
                    or_(
                        AccountFinding.contact_id == record_id,
                        func.lower(AccountFinding.value) == (address or None),
                    )
                )
            )
        else:
            blank = ("title", "city", "bio", "linkedin_url", "work_email")
            timeline, who = InvestorActivity, InvestorActivity.person_id
            person.normalized_name = f"erased person {record_id}"
        person.full_name = "Erased person"
        for name in (*blank, "source_url", "evidence", "lawful_basis_note"):
            setattr(person, name, None)
        person.lawful_basis = LawfulBasis.NONE
        await self._erase_copies(timeline, who == record_id, mine)
        await self.session.execute(update(timeline).where(who == record_id).values(summary=GONE))
        await self.session.execute(
            update(OutreachMessage)
            .where(column == record_id)
            .values(subject=GONE, body_text=GONE, attachments={})
        )
        await self.session.execute(
            update(CampaignRecipient).where(side.recipient_column == record_id).values(note=None)
        )
        await self.session.execute(
            delete(CrmTag).where(CrmTag.kind == kind, CrmTag.record_id == record_id)
        )
        own = select(CrmField.id).where(CrmField.kind == kind)
        await self.session.execute(
            delete(CrmValue).where(CrmValue.record_id == record_id, CrmValue.field_id.in_(own))
        )
        # The reason is recorded; what was removed is not.
        record(self.session, self.by, f"{spec.subject}.erased", spec.subject, record_id,
               reason=reason)  # fmt: skip
        await self.session.flush()

    async def _erase_copies(self, timeline: Any, theirs: Any, messages: Any) -> None:
        """Their replies in tasks, and texts agents wrote to them or about their replies."""
        replies = (
            await self.session.execute(
                select(timeline.id, timeline.summary).where(
                    theirs, timeline.reply_class.is_not(None)
                )
            )
        ).all()
        for _, text in replies:
            await self.session.execute(
                update(WorkItem)
                .where(
                    WorkItem.kind == "reply",
                    WorkItem.description.startswith(text[:2000], autoescape=True),
                )
                .values(title="Reply from an erased person", description=GONE)
            )
        area = "sales" if timeline is SalesActivity else "fundraising"
        about = or_(
            AgentRun.result["message_id"].as_integer().in_(messages),
            AgentRun.inputs["reply_id"].as_integer().in_([i for i, _ in replies]),
        )
        await self.session.execute(
            update(AgentRun)
            .where(AgentRun.area == area, about)
            .values(result={"summary": GONE, "lines": [], "warnings": []})
        )

    async def _one_history(self, spec: Kind, keep_id: int, gone_id: int) -> None:
        """The same investor twice in one round has two histories, and counts twice."""
        if spec.model not in (InvestorFirm, InvestorPerson):
            return
        column = InvestorTarget.firm_id if spec.model is InvestorFirm else InvestorTarget.person_id
        shared = await self.session.scalar(
            select(FundraisingRound.name)
            .join(InvestorTarget, InvestorTarget.round_id == FundraisingRound.id)
            .where(column.in_([keep_id, gone_id]))
            .group_by(FundraisingRound.id, FundraisingRound.name)
            .having(func.count(func.distinct(column)) > 1)
            .limit(1)
        )
        if shared:
            raise DirectoryError(
                f"Both are in the round {shared}, each with its own history. Keep them apart, and "
                "mark one as passed there with the reason."
            )

    def _same_person(self, spec: Kind, keep: Any, gone: Any) -> None:
        """A shared name is not enough to call two people one."""
        one, other = ((getattr(r, spec.email) or "").strip().lower() for r in (keep, gone))
        if one and other and one != other:
            raise DirectoryError(
                "They have different addresses. Correct one of them first if this is one person."
            )
        together = getattr(keep, spec.parent) and getattr(keep, spec.parent) == getattr(
            gone, spec.parent
        )
        if (not one or one != other) and not together:
            raise DirectoryError(
                "Only people with the same address, or at the same organisation, can be merged"
            )

    async def _move_extras(self, kind: RecordKind, spec: Kind, keep_id: int, gone_id: int) -> None:
        """What points at a record by kind and number rather than by foreign key."""
        for model, scope in (
            (CrmTag, CrmTag.kind == kind),
            (CrmValue, CrmValue.field_id.in_(select(CrmField.id).where(CrmField.kind == kind))),
        ):
            same = CrmTag.tag if model is CrmTag else CrmValue.field_id
            held = set(
                await self.session.scalars(select(same).where(scope, model.record_id == keep_id))
            )
            await self.session.execute(
                delete(model)
                .where(scope, model.record_id == gone_id, same.in_(held))
                .execution_options(synchronize_session=False)
            )
            await self.session.execute(
                update(model)
                .where(scope, model.record_id == gone_id)
                .values(record_id=keep_id)
                .execution_options(synchronize_session=False)
            )
        await self.session.execute(
            update(WorkItem)
            .where(WorkItem.subject_type == spec.subject, WorkItem.subject_id == str(gone_id))
            .values(subject_id=str(keep_id))
            .execution_options(synchronize_session=False)
        )
        await self.session.execute(
            delete(CrmSeparate)
            .where(
                CrmSeparate.kind == kind,
                or_(CrmSeparate.first_id == gone_id, CrmSeparate.second_id == gone_id),
            )
            .execution_options(synchronize_session=False)
        )

    def _log(self, kind: RecordKind, record_id: int, what: str, changes: dict[str, Any]) -> None:
        subject = KINDS[kind].subject
        record(self.session, self.by, f"{subject}.{what}", subject, record_id, changes)


def _pointing_at(target: Any) -> list[tuple[Any, Any]]:
    """Every column in the database that refers to this table."""
    return [
        (table, fk.parent)
        for table in Base.metadata.tables.values()
        for fk in table.foreign_keys
        if fk.column.table is target
    ]


def safe_cell(value: Any) -> Any:
    """Text a spreadsheet will not run as a formula."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value
