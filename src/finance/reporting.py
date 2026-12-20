"""Investor updates, monthly close and data-room readiness.

Ported from IR Kit @ 5f1c0b93 (MIT): ``public/js/update-template.js``,
``prompts/monthly-close.md``, ``prompts/data-room-audit.md`` and the tier-1 /
tier-2 checklists in ``public/js/content/playbooks.en.js``.

Three upstream rules are carried over because each prevents a specific
embarrassment in front of investors:

1. **Real data only.** A metric row appears only when the month actually has
   that figure. Upstream puts it plainly: "no placeholder dashes, no ad-hoc row
   debates". A dash in an investor update invites the question you least want.
2. **Prospect-safe variant.** Burn stays, the balance sheet does not. Cash and
   runway are withheld from prospects, who have no claim on them and every
   incentive to time an offer around them.
3. **Gaps stay visibly open.** The data-room audit never invents a placeholder
   document; a missing item is reported as missing.

Composition here is deterministic. Figures come from
:mod:`src.finance.metrics`, so an update's numbers always trace to the books.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Iterable, Mapping, Sequence

from src.finance.metrics import LatestMetrics, MonthDerived

__all__ = [
    "DATA_ROOM_TIER_1",
    "DATA_ROOM_TIER_2",
    "Audience",
    "ChecklistItem",
    "ChecklistState",
    "CloseResult",
    "DataRoomAudit",
    "InvestorUpdate",
    "VarianceFlag",
    "audit_data_room",
    "close_month",
    "compose_investor_update",
]

ZERO = Decimal(0)

#: Month-on-month swing that upstream's close flags for explanation.
VARIANCE_THRESHOLD = Decimal("0.20")


class Audience(StrEnum):
    """Who an update is going to.

    Determines whether the balance sheet is included. ``PROSPECT`` covers
    investors in a live pipeline who have not yet committed.
    """

    INVESTOR = "investor"
    BOARD = "board"
    PROSPECT = "prospect"

    @property
    def includes_balance_sheet(self) -> bool:
        """Whether cash and runway may be disclosed.

        Prospects get burn but not cash or runway: disclosing runway to someone
        deciding whether to invest hands them the timing of your weakness.
        """
        return self is not Audience.PROSPECT


def _money(value: Decimal | None, currency: str) -> str:
    if value is None:
        return "—"
    return f"{currency} {value:,.2f}"


def _pct(value: Decimal | None, *, places: int = 1) -> str:
    if value is None:
        return "—"
    pct = value * Decimal(100)
    sign = "+" if pct >= ZERO else ""
    return f"{sign}{pct:.{places}f}%"


def _num(value: Any) -> str:
    if value is None:
        return "—"
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return str(value)


@dataclass(frozen=True)
class InvestorUpdate:
    """A composed update, ready for human editing before it is sent."""

    subject: str
    body_markdown: str
    audience: Audience
    as_of_month: str
    included_metrics: tuple[str, ...] = ()
    withheld_metrics: tuple[str, ...] = ()
    figures_approved: bool = False

    @property
    def is_sendable(self) -> bool:
        """Whether this may go out as-is.

        Requires approved figures. An update built on draft numbers is a draft,
        however finished the prose looks.
        """
        return self.figures_approved


def _metric_rows(
    metrics: LatestMetrics, *, audience: Audience, currency: str
) -> tuple[list[str], list[str], list[str]]:
    """Build the canonical metric table.

    Returns the markdown rows, the metric keys included, and the keys withheld,
    so a caller can show exactly what an audience was and was not told.
    """
    rows: list[str] = []
    included: list[str] = []
    withheld: list[str] = []

    def add(label: str, value: str, key: str) -> None:
        rows.append(f"| {label} | {value} |")
        included.append(key)

    revenue = _money(metrics.revenue, currency)
    mom = "— MoM" if metrics.mom is None else f"{_pct(metrics.mom)} MoM"
    add("Revenue (total)", f"{revenue} ({mom})", "revenue")

    if metrics.arr_run_rate is not None:
        add(
            "Revenue run-rate (12x monthly)",
            _money(metrics.arr_run_rate, currency),
            "arr_run_rate",
        )

    # Optional rows appear only where the month carries the figure.
    if metrics.rev_per_invoice is not None:
        detail = _money(metrics.rev_per_invoice, currency)
        if metrics.rev_per_invoice_mom is not None:
            detail += f" ({_pct(metrics.rev_per_invoice_mom)} MoM)"
        if metrics.invoices is not None:
            count = int(metrics.invoices)
            detail += f" · {count} invoice{'' if count == 1 else 's'}"
        add("Avg revenue per invoice", detail, "rev_per_invoice")

    if metrics.users is not None:
        detail = _num(metrics.users)
        if metrics.users_mom is not None:
            detail += f" ({_pct(metrics.users_mom)} MoM)"
        add("Registered users", detail, "users")

    if metrics.traffic is not None:
        detail = _num(metrics.traffic)
        if metrics.traffic_yoy is not None:
            detail += f" ({_pct(metrics.traffic_yoy, places=0)} YoY)"
        add("Monthly traffic", detail, "traffic")

    if metrics.pages is not None:
        add("Daily connected pages", _num(metrics.pages), "pages")

    if metrics.platforms is not None or metrics.paying is not None:
        add(
            "Client platforms (paying/total)",
            f"{_num(metrics.paying)} / {_num(metrics.platforms)}",
            "platforms",
        )

    burn = (
        "cash-flow positive"
        if metrics.cash_flow_positive
        else f"{_money(metrics.monthly_burn, currency)}/mo"
    )
    add("Net burn (3-mo avg)", burn, "burn")

    if audience.includes_balance_sheet:
        runway = (
            "cash-flow positive"
            if metrics.runway is None
            else f"{metrics.runway:.1f} mo"
        )
        add(
            "Cash / runway",
            f"{_money(metrics.cash, currency)} / {runway}",
            "cash_runway",
        )
        if metrics.zero_cash:
            add("Projected zero-cash month", metrics.zero_cash, "zero_cash")
    else:
        withheld.extend(["cash_runway", "zero_cash"])

    if metrics.headcount is not None:
        add("Headcount", _num(metrics.headcount), "headcount")

    return rows, included, withheld


def compose_investor_update(
    metrics: LatestMetrics,
    *,
    company_name: str,
    audience: Audience = Audience.INVESTOR,
    currency: str = "INR",
    highlights: Sequence[str] = (),
    lowlights: Sequence[str] = (),
    asks: Sequence[str] = (),
    tldr: str | None = None,
    figures_approved: bool = False,
) -> InvestorUpdate:
    """Compose an investor update from verified figures.

    Follows the upstream skeleton: TL;DR, metrics, highlights, lowlights, asks.
    Narrative sections are supplied by the founder; this function never invents
    them, and an empty section says so rather than being quietly dropped — an
    update with no lowlights is a claim, and should look like one.

    Args:
        metrics: Figures from the deterministic engine.
        company_name: Appears in the subject line.
        audience: Controls whether cash and runway are included.
        currency: Currency label.
        highlights, lowlights, asks: Founder-written bullets.
        tldr: One-line summary. Generated from revenue movement if omitted.
        figures_approved: Whether the underlying period cleared review. Drives
            :attr:`InvestorUpdate.is_sendable`.
    """
    rows, included, withheld = _metric_rows(
        metrics, audience=audience, currency=currency
    )

    headline = ""
    if metrics.mom is not None:
        headline = f": Revenue {_pct(metrics.mom)} MoM"
    subject = f"{company_name} · {metrics.month} Update{headline}"

    if tldr is None:
        if metrics.mom is None:
            tldr = f"{metrics.month} close. See metrics below."
        else:
            direction = "up" if metrics.mom >= ZERO else "down"
            tldr = (
                f"Revenue {direction} {_pct(metrics.mom)} month on month "
                f"in {metrics.month}."
            )

    def section(title: str, items: Sequence[str], empty: str) -> str:
        if not items:
            return f"## {title}\n\n_{empty}_"
        body = "\n".join(f"- {item}" for item in items)
        return f"## {title}\n\n{body}"

    blocks = [
        f"# {company_name} — {metrics.month}",
        f"**TL;DR** {tldr}",
        "## Metrics\n\n| Metric | Value |\n| --- | --- |\n" + "\n".join(rows),
        section("Highlights", highlights, "No highlights recorded for this month."),
        section("Lowlights", lowlights, "No lowlights recorded. State them plainly if there were any."),
        section("Asks", asks, "No asks this month."),
    ]

    if not figures_approved:
        blocks.insert(
            1,
            "> **DRAFT — figures not yet reviewed.** Do not send until the "
            "underlying financial period has been approved.",
        )

    if audience is Audience.PROSPECT:
        blocks.append(
            "_Cash and runway are withheld from this version._"
        )

    return InvestorUpdate(
        subject=subject,
        body_markdown="\n\n".join(blocks),
        audience=audience,
        as_of_month=metrics.month,
        included_metrics=tuple(included),
        withheld_metrics=tuple(withheld),
        figures_approved=figures_approved,
    )


# ---------------------------------------------------------------------------
# Monthly close
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class VarianceFlag:
    """A month-on-month movement large enough to need an explanation."""

    field: str
    previous: Decimal
    current: Decimal
    change_ratio: Decimal

    @property
    def direction(self) -> str:
        return "up" if self.change_ratio >= ZERO else "down"

    def render(self) -> str:
        return (
            f"{self.field} {self.direction} {_pct(self.change_ratio)} "
            f"({self.previous} -> {self.current})"
        )


@dataclass(frozen=True)
class CloseResult:
    """Outcome of closing a month."""

    month: str
    flags: tuple[VarianceFlag, ...] = ()
    missing_fields: tuple[str, ...] = ()
    metrics: LatestMetrics | None = None

    @property
    def needs_explanation(self) -> bool:
        return bool(self.flags)

    @property
    def is_complete(self) -> bool:
        """Whether every tracked field was supplied.

        Missing values are reported, never inferred. Upstream is explicit:
        "Missing values stay unset, never invented."
        """
        return not self.missing_fields

    def render(self) -> str:
        lines = [f"Close {self.month}"]
        if self.missing_fields:
            lines.append(
                "  Unset fields (left unset, not inferred): "
                + ", ".join(self.missing_fields)
            )
        if self.flags:
            lines.append("  Variance flags needing a one-line why:")
            lines.extend(f"    - {f.render()}" for f in self.flags)
        else:
            lines.append("  No material month-on-month variance.")
        return "\n".join(lines)


_CLOSE_FIELDS = ("saas", "ads", "fde", "otherRev", "payroll", "infra", "other")


def close_month(
    series: Sequence[MonthDerived],
    *,
    month: str,
    metrics: LatestMetrics | None = None,
    threshold: Decimal = VARIANCE_THRESHOLD,
) -> CloseResult:
    """Close a month, flagging material variance and unset fields.

    Args:
        series: Derived months, ascending. The month being closed and its
            predecessor are read from here.
        month: The ``YYYY-MM`` being closed.
        metrics: Headline metrics to attach, if already computed.
        threshold: Movement that triggers a flag. Defaults to the 20% upstream
            uses.

    Returns:
        Flags and unset fields. An unset field is reported rather than treated
        as zero, because a zero that was never entered reads as a real result.
    """
    by_month = {m.month: m for m in series}
    current = by_month.get(month)
    if current is None:
        return CloseResult(month=month, missing_fields=tuple(_CLOSE_FIELDS))

    ordered = sorted(by_month)
    index = ordered.index(month)
    previous = by_month[ordered[index - 1]] if index > 0 else None

    missing = tuple(
        field for field in _CLOSE_FIELDS if current.get(field) is None
    )

    flags: list[VarianceFlag] = []
    if previous is not None:
        for field in _CLOSE_FIELDS:
            before = previous.get(field)
            after = current.get(field)
            if before in (None, 0, ZERO) or after is None:
                continue
            before_d, after_d = Decimal(str(before)), Decimal(str(after))
            if before_d == ZERO:
                continue
            ratio = (after_d - before_d) / abs(before_d)
            if abs(ratio) >= threshold:
                flags.append(
                    VarianceFlag(
                        field=field,
                        previous=before_d,
                        current=after_d,
                        change_ratio=ratio,
                    )
                )

    return CloseResult(
        month=month,
        flags=tuple(flags),
        missing_fields=missing,
        metrics=metrics,
    )


# ---------------------------------------------------------------------------
# Data room
# ---------------------------------------------------------------------------

#: Tier 1 — needed for the current round. Taken from IR Kit's playbook.
DATA_ROOM_TIER_1: tuple[str, ...] = (
    "One-pager / investment memo",
    "Pitch deck (dated)",
    "Product demo video or sandbox access",
    "Certificate of incorporation + good standing",
    "Metrics summary with written definitions",
    "Usage/traffic evidence",
    "Client list: paying vs free, contract type, renewals",
    "Revenue detail: monthly series behind the growth claim",
    "Current cap table export",
    "All executed SAFEs + side letters",
    "Form of SAFE for this round",
    "Bank statement supporting stated cash",
    "IP assignments: founder, every engineer, every contractor",
)

#: Tier 2 — build toward a priced round.
DATA_ROOM_TIER_2: tuple[str, ...] = (
    "Audited or reviewed financial statements",
    "Customer contracts and order forms",
    "Employment agreements and offer letters",
    "Board consents and minutes",
    "Insurance certificates",
    "Trademark and patent filings",
    "Security and data-protection policies",
    "Vendor and supplier agreements",
)

#: Items that stall a wire. Reported first regardless of tier.
HARD_BLOCKERS: frozenset[str] = frozenset(
    {
        "IP assignments: founder, every engineer, every contractor",
        "All executed SAFEs + side letters",
        "Current cap table export",
        "Bank statement supporting stated cash",
    }
)

#: Financial evidence older than this is stale for diligence.
STALE_AFTER_DAYS = 183


class ChecklistState(StrEnum):
    PRESENT = "present"
    MISSING = "missing"
    STALE = "stale"


@dataclass(frozen=True)
class ChecklistItem:
    """One data-room item and its state."""

    name: str
    tier: int
    state: ChecklistState
    is_blocker: bool = False
    document_uri: str | None = None
    dated: date | None = None
    note: str | None = None

    def render(self) -> str:
        mark = {
            ChecklistState.PRESENT: "present",
            ChecklistState.MISSING: "MISSING",
            ChecklistState.STALE: "STALE",
        }[self.state]
        prefix = "BLOCKER " if self.is_blocker and self.state != ChecklistState.PRESENT else ""
        return f"{prefix}[{mark}] tier {self.tier}: {self.name}"


@dataclass(frozen=True)
class DataRoomAudit:
    """Result of auditing a data room against the checklists."""

    items: tuple[ChecklistItem, ...] = ()
    inconsistencies: tuple[str, ...] = ()

    @property
    def blockers(self) -> tuple[ChecklistItem, ...]:
        """Unresolved hard blockers, which stall wires."""
        return tuple(
            i
            for i in self.items
            if i.is_blocker and i.state != ChecklistState.PRESENT
        )

    @property
    def missing(self) -> tuple[ChecklistItem, ...]:
        return tuple(i for i in self.items if i.state == ChecklistState.MISSING)

    @property
    def stale(self) -> tuple[ChecklistItem, ...]:
        return tuple(i for i in self.items if i.state == ChecklistState.STALE)

    @property
    def tier_1_complete(self) -> bool:
        return not any(
            i.tier == 1 and i.state != ChecklistState.PRESENT for i in self.items
        )

    @property
    def is_wire_ready(self) -> bool:
        """Whether anything known to stall a wire is outstanding."""
        return not self.blockers and not self.inconsistencies

    def punch_list(self) -> str:
        """Ordered punch list, blockers first.

        No placeholder entries: a real gap stays visibly open, as upstream
        requires.
        """
        lines = ["# Data room punch list", ""]

        if self.inconsistencies:
            lines.append("## Inconsistencies (the #1 diligence red flag)")
            lines.extend(f"- {i}" for i in self.inconsistencies)
            lines.append("")

        if self.blockers:
            lines.append("## Hard blockers — these stall wires")
            lines.extend(f"- {i.name}" for i in self.blockers)
            lines.append("")

        other_missing = [i for i in self.missing if not i.is_blocker]
        if other_missing:
            lines.append("## Missing")
            lines.extend(f"- (tier {i.tier}) {i.name}" for i in other_missing)
            lines.append("")

        if self.stale:
            lines.append("## Stale — present but out of date")
            lines.extend(
                f"- {i.name}" + (f" (dated {i.dated})" if i.dated else "")
                for i in self.stale
            )
            lines.append("")

        if self.is_wire_ready and self.tier_1_complete:
            lines.append("Tier 1 complete and no blockers outstanding.")

        return "\n".join(lines).rstrip()


def audit_data_room(
    present: Mapping[str, Any] | None = None,
    *,
    as_of: date | None = None,
    cap_table_shares: Decimal | None = None,
    data_room_cap_table_shares: Decimal | None = None,
    metrics_revenue: Decimal | None = None,
    data_room_revenue: Decimal | None = None,
) -> DataRoomAudit:
    """Audit a data room against the tier-1 and tier-2 checklists.

    Args:
        present: Item name to either a URI string or a mapping with ``uri`` and
            ``dated``. Absent names are reported missing.
        as_of: Date to judge staleness against. Defaults to today.
        cap_table_shares: Authoritative share count from the platform.
        data_room_cap_table_shares: Share count in the data-room export.
        metrics_revenue: Authoritative revenue figure.
        data_room_revenue: Revenue stated in the data-room one-pager.

    Returns:
        Items with their states, plus any cross-document inconsistencies.
        Inconsistent numbers are surfaced separately because, as upstream notes,
        they are the single biggest diligence red flag — worse than a gap,
        because a gap is honest.
    """
    present = present or {}
    as_of = as_of or date.today()
    items: list[ChecklistItem] = []

    for tier, names in ((1, DATA_ROOM_TIER_1), (2, DATA_ROOM_TIER_2)):
        for name in names:
            entry = present.get(name)
            blocker = name in HARD_BLOCKERS

            if entry is None:
                items.append(
                    ChecklistItem(
                        name=name,
                        tier=tier,
                        state=ChecklistState.MISSING,
                        is_blocker=blocker,
                    )
                )
                continue

            if isinstance(entry, Mapping):
                uri = entry.get("uri")
                dated = entry.get("dated")
            else:
                uri, dated = str(entry), None

            if isinstance(dated, datetime):
                dated = dated.date()

            state = ChecklistState.PRESENT
            note = None
            if dated is None:
                # Upstream treats an undated document as stale: diligence cannot
                # tell a current statement from a two-year-old one.
                state = ChecklistState.STALE
                note = "undated"
            elif (as_of - dated).days > STALE_AFTER_DAYS:
                state = ChecklistState.STALE
                note = f"older than {STALE_AFTER_DAYS} days"

            items.append(
                ChecklistItem(
                    name=name,
                    tier=tier,
                    state=state,
                    is_blocker=blocker,
                    document_uri=uri,
                    dated=dated,
                    note=note,
                )
            )

    inconsistencies: list[str] = []
    if (
        cap_table_shares is not None
        and data_room_cap_table_shares is not None
        and cap_table_shares != data_room_cap_table_shares
    ):
        inconsistencies.append(
            f"Cap table export shows {data_room_cap_table_shares} shares; the "
            f"platform holds {cap_table_shares}"
        )
    if (
        metrics_revenue is not None
        and data_room_revenue is not None
        and metrics_revenue != data_room_revenue
    ):
        inconsistencies.append(
            f"Data-room one-pager states revenue {data_room_revenue}; the books "
            f"show {metrics_revenue}"
        )

    return DataRoomAudit(items=tuple(items), inconsistencies=tuple(inconsistencies))
