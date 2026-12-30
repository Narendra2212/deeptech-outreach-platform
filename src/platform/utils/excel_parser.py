"""Stateless Excel (.xlsx) and CSV parser for Email Campaign recipient imports."""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field

from openpyxl import load_workbook

from src.platform.errors import ValidationError
from src.platform.utils.domain import normalize_email

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

_HEADER_ALIASES: dict[str, str] = {
    "email": "email",
    "email id": "email",
    "email_id": "email",
    "email address": "email",
    "e-mail": "email",
    "e-mail address": "email",
    "work email": "email",
    "work_email": "email",
    "contact email": "email",
    "official email": "email",
    "mail": "email",
    "name": "full_name",
    "full name": "full_name",
    "full_name": "full_name",
    "contact": "full_name",
    "contact name": "full_name",
    "person": "full_name",
    "partner": "full_name",
    "partner name": "full_name",
    "investor name": "full_name",
    "founder": "full_name",
    "company": "organization",
    "company name": "organization",
    "organization": "organization",
    "organisation": "organization",
    "firm": "organization",
    "firm name": "organization",
    "fund": "organization",
    "fund name": "organization",
    "vc": "organization",
    "vc name": "organization",
    "investor": "organization",
    "account": "organization",
    "title": "role",
    "role": "role",
    "job title": "role",
    "designation": "role",
    "position": "role",
    "note": "note",
    "notes": "note",
    "personal note": "note",
    "custom_note": "note",
    "remarks": "note",
    "subject": "subject",
    "body": "body",
    "message": "body",
}


@dataclass(frozen=True, slots=True)
class ParsedRecipientRow:
    row_number: int
    email: str
    full_name: str
    organization: str
    role: str | None = None
    note: str | None = None
    subject: str | None = None
    body: str | None = None
    extra: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ExcelParseResult:
    valid_rows: list[ParsedRecipientRow]
    invalid_rows: list[dict[str, str | int]]
    duplicate_emails: list[str]
    detected_columns: list[str]


def _normalize_header(raw: object) -> str:
    return re.sub(r"\s+", " ", str(raw or "").strip().lower())


def _extract_raw_rows(filename: str, content: bytes) -> list[dict[str, str]]:
    lower = filename.lower()
    if lower.endswith(".xlsx") or lower.endswith(".xlsm"):
        try:
            wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        except Exception as exc:  # noqa: BLE001
            raise ValidationError(
                f"Could not read Excel workbook ({type(exc).__name__}). "
                "Make sure it is a valid, non-password-protected .xlsx file (or export as .csv)."
            ) from exc
        try:
            ws = wb.active
            if ws is None:
                raise ValidationError("Excel workbook contains no sheets.")
            rows_iter = ws.iter_rows(values_only=True)
            headers_raw = next(rows_iter, None)
            if not headers_raw:
                raise ValidationError("Excel sheet is empty.")
            headers = [_normalize_header(h) for h in headers_raw]
            records: list[dict[str, str]] = []
            for row in rows_iter:
                if not any(cell is not None and str(cell).strip() for cell in row):
                    continue
                rec = {
                    headers[i]: str(row[i]).strip() if i < len(row) and row[i] is not None else ""
                    for i in range(len(headers))
                    if headers[i]
                }
                records.append(rec)
            return records
        finally:
            wb.close()

    if lower.endswith(".csv") or lower.endswith(".tsv"):
        text = content.decode("utf-8-sig", errors="replace")
        dialect = csv.excel_tab if lower.endswith(".tsv") else csv.excel
        reader = csv.DictReader(io.StringIO(text), dialect=dialect)
        if not reader.fieldnames:
            raise ValidationError("CSV file has no header row.")
        records = []
        for raw_row in reader:
            cleaned = {
                _normalize_header(k): str(v or "").strip()
                for k, v in raw_row.items()
                if k and _normalize_header(k)
            }
            if any(cleaned.values()):
                records.append(cleaned)
        return records

    raise ValidationError("Unsupported file format. Upload an .xlsx or .csv file.")


def parse_recipient_sheet(filename: str, content: bytes, *, max_rows: int = 1000) -> ExcelParseResult:
    """Parse an uploaded Excel or CSV sheet into validated recipient rows."""
    if not content:
        raise ValidationError("Uploaded file is empty.")

    raw_rows = _extract_raw_rows(filename, content)
    if not raw_rows:
        raise ValidationError("No data rows found in uploaded sheet.")
    if len(raw_rows) > max_rows:
        raise ValidationError(f"Sheet has {len(raw_rows)} rows; maximum supported per upload is {max_rows}.")

    detected = list(raw_rows[0].keys())
    valid: list[ParsedRecipientRow] = []
    invalid: list[dict[str, str | int]] = []
    duplicates: list[str] = []
    seen_emails: set[str] = set()

    for idx, raw in enumerate(raw_rows, start=2):
        mapped: dict[str, str] = {}
        extra: dict[str, str] = {}
        for col, val in raw.items():
            canonical = _HEADER_ALIASES.get(col)
            if canonical and not mapped.get(canonical):
                mapped[canonical] = val
            elif val:
                extra[col] = val

        email = normalize_email(mapped.get("email", ""))
        if not email or not _EMAIL_RE.match(email):
            invalid.append({"row": idx, "email": email, "reason": "Missing or invalid email address"})
            continue
        if email in seen_emails:
            duplicates.append(email)
            continue
        seen_emails.add(email)

        local_part, _, domain_part = email.partition("@")
        full_name = (mapped.get("full_name") or local_part.replace(".", " ").replace("_", " ").title())[:200]
        org = (mapped.get("organization") or domain_part.split(".")[0].title())[:280]
        role = (mapped.get("role") or "")[:200] or None
        subject = (mapped.get("subject") or "")[:480] or None

        valid.append(
            ParsedRecipientRow(
                row_number=idx,
                email=email[:300],
                full_name=full_name,
                organization=org,
                role=role,
                note=mapped.get("note") or None,
                subject=subject,
                body=mapped.get("body") or None,
                extra=extra,
            )
        )

    return ExcelParseResult(
        valid_rows=valid,
        invalid_rows=invalid,
        duplicate_emails=duplicates,
        detected_columns=detected,
    )


def render_template_text(text: str, *, full_name: str, organization: str, role: str | None = None, note: str | None = None, sender_name: str = "") -> str:
    """Safely substitute supported campaign tokens with recipient Excel/CRM fields."""
    replacements = {
        "{{name}}": full_name,
        "{{full_name}}": full_name,
        "{{first_name}}": full_name.split()[0] if full_name.strip() else full_name,
        "{{company}}": organization,
        "{{organization}}": organization,
        "{{role}}": role or "",
        "{{note}}": note or "",
        "{{sender}}": sender_name,
        "{{sender_name}}": sender_name,
    }
    rendered = text
    for token, value in replacements.items():
        rendered = rendered.replace(token, value)
    return rendered
