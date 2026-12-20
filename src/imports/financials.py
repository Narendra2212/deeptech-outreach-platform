"""CSV import for financial periods and cap-table records.

The platform ships with empty financial tables, deliberately: inventing figures
would poison the audit trail that the whole approval system exists to protect.
This module is how real data gets in.

Design rules
------------
* **Everything imports as DRAFT.** An import is a data-entry step, not a
  review. A figure becomes usable externally only when a person approves it.
* **Decimal from text.** Values are parsed straight from the CSV string to
  :class:`~decimal.Decimal`. Going via ``float`` would corrupt cents before the
  value ever reached the database.
* **Validate everything, then write.** A file is checked in full before a single
  row is inserted, so a bad row at line 200 cannot leave 199 rows behind.
* **Blank is unset, not zero.** An empty cell means the figure is unknown. A
  zero that was never entered reads as a real result.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.constants import (
    FinancialAuditAction,
    FinancialBasis,
    ReviewStatus,
    StakeholderType,
)
from src.database.models import CapTableStakeholder, FinancialPeriod
from src.finance.service import FinancialService
from src.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "FinancialImporter",
    "FinancialImportError",
    "ImportReport",
    "RowError",
    "parse_decimal_cell",
]

MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

#: Period columns accepted in a CSV, mapped to the model attribute.
PERIOD_COLUMNS: dict[str, str] = {
    "saas": "saas",
    "ads": "ads",
    "fde": "fde",
    "other_rev": "other_rev",
    "payroll": "payroll",
    "infra": "infra",
    "other": "other",
    "inflow": "inflow",
}

INTEGER_COLUMNS = (
    "headcount",
    "traffic",
    "pages",
    "platforms",
    "paying",
    "invoices",
    "users",
)


class FinancialImportError(RuntimeError):
    """Raised when a file cannot be imported at all."""


@dataclass(frozen=True)
class RowError:
    """A validation failure on one row."""

    line: int
    column: str | None
    message: str

    def render(self) -> str:
        where = f"line {self.line}"
        if self.column:
            where += f", column '{self.column}'"
        return f"{where}: {self.message}"


@dataclass
class ImportReport:
    """Outcome of an import attempt."""

    created: int = 0
    skipped: int = 0
    errors: list[RowError] = field(default_factory=list)
    dry_run: bool = False

    @property
    def ok(self) -> bool:
        return not self.errors

    def render(self) -> str:
        mode = "DRY RUN" if self.dry_run else "IMPORT"
        lines = [
            f"{mode}: {self.created} created, {self.skipped} skipped, " f"{len(self.errors)} errors"
        ]
        lines.extend(f"  {e.render()}" for e in self.errors)
        return "\n".join(lines)


def parse_decimal_cell(
    raw: str | None, *, column: str, line: int
) -> tuple[Decimal | None, RowError | None]:
    """Parse a monetary cell.

    Returns ``(None, None)`` for a blank cell: blank means unset, which the
    calculation engine treats differently from zero. Thousands separators and a
    leading currency symbol are tolerated, because real exports contain them.
    """
    if raw is None:
        return None, None

    text = raw.strip()
    if not text:
        return None, None

    cleaned = re.sub(r"[,\s]", "", text)
    cleaned = re.sub(r"^[^\d\-.]+", "", cleaned)

    if not cleaned:
        return None, RowError(line, column, f"{text!r} is not a number")

    try:
        return Decimal(cleaned), None
    except InvalidOperation:
        return None, RowError(line, column, f"{text!r} is not a valid decimal")


def _parse_int_cell(
    raw: str | None, *, column: str, line: int
) -> tuple[int | None, RowError | None]:
    if raw is None or not raw.strip():
        return None, None
    cleaned = re.sub(r"[,\s]", "", raw.strip())
    try:
        value = int(cleaned)
    except ValueError:
        return None, RowError(line, column, f"{raw.strip()!r} is not a whole number")
    if value < 0:
        return None, RowError(line, column, "must not be negative")
    return value, None


class FinancialImporter:
    """Imports financial periods and cap-table rows from CSV."""

    def __init__(self, session: AsyncSession):
        self.session = session
        self.service = FinancialService(session)

    # -- periods ---------------------------------------------------------

    async def import_periods(
        self,
        content: str,
        *,
        actor: str,
        basis: FinancialBasis = FinancialBasis.ACTUAL,
        currency: str = "INR",
        dry_run: bool = False,
    ) -> ImportReport:
        """Import monthly financial periods.

        Expects a header row with at least ``month``. Any of the revenue, cost
        and operating columns may follow in any order; unknown columns are
        ignored rather than rejected, since real exports carry extra fields.

        Args:
            content: The CSV text.
            actor: Who is importing. Recorded against every created period.
            basis: Whether these rows are actuals, a forecast or assumptions.
            currency: Currency for the imported figures.
            dry_run: Validate and report without writing.

        Returns:
            A report. When ``errors`` is non-empty **nothing was written**, so a
            partial import cannot leave the books half-updated.
        """
        report = ImportReport(dry_run=dry_run)

        try:
            reader = csv.DictReader(io.StringIO(content))
            rows = list(reader)
        except csv.Error as exc:
            raise FinancialImportError(f"Could not parse CSV: {exc}") from exc

        if not reader.fieldnames:
            raise FinancialImportError("CSV has no header row")
        if "month" not in {f.strip().lower() for f in reader.fieldnames}:
            raise FinancialImportError("CSV must have a 'month' column")

        existing = {p.month for p in await self.service.list_periods(basis=basis)}

        staged: list[FinancialPeriod] = []
        seen: set[str] = set()

        for index, row in enumerate(rows, start=2):  # line 1 is the header
            normalized = {
                (k or "").strip().lower(): (v if v is None else str(v)) for k, v in row.items()
            }
            month = (normalized.get("month") or "").strip()

            if not month:
                report.errors.append(RowError(index, "month", "is required"))
                continue
            if not MONTH_RE.match(month):
                report.errors.append(RowError(index, "month", f"{month!r} is not YYYY-MM"))
                continue
            if month in seen:
                report.errors.append(RowError(index, "month", f"{month} appears more than once"))
                continue
            seen.add(month)

            if month in existing:
                # Amending an existing period is a reviewed change, not an
                # import. Skipping protects figures that may already be approved.
                report.skipped += 1
                continue

            period = FinancialPeriod(
                month=month,
                basis=basis,
                review_status=ReviewStatus.DRAFT,
                currency=currency.upper(),
            )

            row_failed = False
            for column, attribute in PERIOD_COLUMNS.items():
                value, error = parse_decimal_cell(normalized.get(column), column=column, line=index)
                if error:
                    report.errors.append(error)
                    row_failed = True
                    continue
                setattr(period, attribute, value)

            for column in INTEGER_COLUMNS:
                value, error = _parse_int_cell(normalized.get(column), column=column, line=index)
                if error:
                    report.errors.append(error)
                    row_failed = True
                    continue
                setattr(period, column, value)

            note = (normalized.get("notes") or "").strip()
            if note:
                period.notes = note

            if not row_failed:
                staged.append(period)

        if report.errors:
            logger.warning("Financial import rejected", errors=len(report.errors), actor=actor)
            return report

        report.created = len(staged)

        if dry_run:
            return report

        for period in staged:
            self.session.add(period)
        await self.session.flush()

        for period in staged:
            await self.service.record_audit(
                entity_type="financial_period",
                entity_id=period.id,
                action=FinancialAuditAction.CREATED,
                actor=actor,
                reason="CSV import",
                changes={"month": period.month, "basis": str(basis)},
            )

        logger.info(
            "Financial periods imported",
            created=report.created,
            skipped=report.skipped,
            actor=actor,
        )
        return report

    # -- cap table -------------------------------------------------------

    async def import_cap_table(
        self,
        content: str,
        *,
        actor: str,
        dry_run: bool = False,
    ) -> ImportReport:
        """Import cap-table stakeholders.

        Expects ``name`` and ``shares``; ``type`` and ``share_class`` are
        optional. A ``type`` of ``pool`` marks the unallocated option pool,
        which the round model treats separately from issued stock.
        """
        report = ImportReport(dry_run=dry_run)

        reader = csv.DictReader(io.StringIO(content))
        rows = list(reader)

        if not reader.fieldnames:
            raise FinancialImportError("CSV has no header row")
        headers = {f.strip().lower() for f in reader.fieldnames}
        for required in ("name", "shares"):
            if required not in headers:
                raise FinancialImportError(f"CSV must have a '{required}' column")

        existing_result = await self.session.execute(select(CapTableStakeholder.name))
        existing = {n for (n,) in existing_result.all()}

        staged: list[CapTableStakeholder] = []
        valid_types = {t.value for t in StakeholderType}

        for index, row in enumerate(rows, start=2):
            normalized = {
                (k or "").strip().lower(): (v if v is None else str(v)) for k, v in row.items()
            }
            name = (normalized.get("name") or "").strip()

            if not name:
                report.errors.append(RowError(index, "name", "is required"))
                continue
            if name in existing:
                report.skipped += 1
                continue

            shares, error = parse_decimal_cell(
                normalized.get("shares"), column="shares", line=index
            )
            if error:
                report.errors.append(error)
                continue
            if shares is None:
                report.errors.append(RowError(index, "shares", "is required"))
                continue
            if shares < 0:
                report.errors.append(RowError(index, "shares", "must not be negative"))
                continue

            raw_type = (normalized.get("type") or "common").strip().lower()
            if raw_type not in valid_types:
                report.errors.append(
                    RowError(
                        index,
                        "type",
                        f"{raw_type!r} is not one of {sorted(valid_types)}",
                    )
                )
                continue

            staged.append(
                CapTableStakeholder(
                    name=name,
                    stakeholder_type=StakeholderType(raw_type),
                    shares=shares,
                    share_class=(normalized.get("share_class") or "").strip() or None,
                    review_status=ReviewStatus.DRAFT,
                )
            )

        if report.errors:
            return report

        report.created = len(staged)
        if dry_run:
            return report

        for stakeholder in staged:
            self.session.add(stakeholder)
        await self.session.flush()

        logger.info("Cap table imported", created=report.created, skipped=report.skipped)
        return report
