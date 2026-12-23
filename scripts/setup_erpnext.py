"""Prepare a new ERPNext site for this platform.

Run once by whoever installs ERPNext. Using the administrator password it:

* completes the setup wizard for the company, if that has not been done;
* adds the ``aerora_ref`` field that makes document creation repeatable;
* creates the platform's own ERPNext user with only the roles it needs, and
  prints an API key for it, to be entered under Settings.

The administrator password is used here and stored nowhere. Safe to run again,
except that each run issues a new API secret and the old one stops working.

    ERP_BASE_URL=... ERP_ADMIN_PASSWORD=... python scripts/setup_erpnext.py \\
        --company "Aerora Dynamics Private Limited" --abbr ADPL
"""

import argparse
import datetime
import json
import os
import sys

import httpx

#: example.com is reserved, so no mail for this account can ever reach anyone.
SERVICE_USER = "aerora.platform@example.com"
SERVICE_ROLES = [
    "Accounts Manager",
    "Accounts User",
    "Item Manager",
    "Manufacturing Manager",
    "Manufacturing User",
    "Projects Manager",
    "Projects User",
    "Purchase Manager",
    "Purchase User",
    "Purchase Master Manager",
    "Quality Manager",
    "Sales Manager",
    "Sales User",
    "Sales Master Manager",
    "Stock Manager",
    "Stock User",
]
#: Documents the platform creates, and so must be able to find again.
REFERENCED = [
    "Customer",
    "Supplier",
    "Item",
    "Sales Order",
    "Project",
    "Material Request",
    "Purchase Order",
]


def call(client: httpx.Client, method: str, path: str, **kwargs):
    reply = client.request(method, path, **kwargs)
    if reply.status_code >= 400:
        raise SystemExit(f"{method} {path}: HTTP {reply.status_code}\n{reply.text[:2000]}")
    return reply.json()


def fiscal_year(today: datetime.date) -> tuple[str, str]:
    """India's financial year, April to March."""
    start = today.year if today.month >= 4 else today.year - 1
    return f"{start}-04-01", f"{start + 1}-03-31"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--company", required=True)
    parser.add_argument("--abbr", required=True)
    args = parser.parse_args()
    try:
        base, password = os.environ["ERP_BASE_URL"], os.environ["ERP_ADMIN_PASSWORD"]
    except KeyError as exc:
        print(f"{exc.args[0]} is not set", file=sys.stderr)
        return 2

    with httpx.Client(base_url=base, timeout=300) as client:
        call(client, "POST", "/api/method/login", data={"usr": "Administrator", "pwd": password})

        companies = call(client, "GET", "/api/resource/Company")["data"]
        if not companies:
            start, end = fiscal_year(datetime.date.today())
            call(
                client,
                "POST",
                "/api/method/frappe.desk.page.setup_wizard.setup_wizard.setup_complete",
                data={
                    "args": json.dumps(
                        {
                            "language": "English",
                            "country": "India",
                            "timezone": "Asia/Kolkata",
                            "currency": "INR",
                            "company_name": args.company,
                            "company_abbr": args.abbr,
                            "chart_of_accounts": "Standard",
                            "fy_start_date": start,
                            "fy_end_date": end,
                            "setup_demo": 0,
                            "enable_telemetry": 0,
                        }
                    )
                },
            )
            print(f"Company created: {args.company}")
        elif args.company not in {c["name"] for c in companies}:
            raise SystemExit(f"This site belongs to {[c['name'] for c in companies]}")

        for doctype in REFERENCED:
            name = f"{doctype}-aerora_ref"
            if client.get(f"/api/resource/Custom Field/{name}").status_code == 404:
                call(
                    client,
                    "POST",
                    "/api/resource/Custom Field",
                    json={
                        "dt": doctype,
                        "fieldname": "aerora_ref",
                        "label": "Platform reference",
                        "fieldtype": "Data",
                        "unique": 1,
                        "no_copy": 1,
                        "read_only": 1,
                    },
                )
        print("Reference fields ready")

        # Quotations carry one GST figure. How it splits into CGST, SGST or IGST
        # depends on the place of supply and is for an accountant to settle, so
        # orders hold it here and the platform refuses to invoice against it.
        abbr = call(client, "GET", f"/api/resource/Company/{args.company}")["data"]["abbr"]
        account = f"GST To Be Classified - {abbr}"
        if client.get(f"/api/resource/Account/{account}").status_code == 404:
            call(
                client,
                "POST",
                "/api/resource/Account",
                json={
                    "account_name": "GST To Be Classified",
                    "parent_account": f"Duties and Taxes - {abbr}",
                    "company": args.company,
                    "account_type": "Tax",
                },
            )

        roles = [{"role": r} for r in SERVICE_ROLES]
        if client.get(f"/api/resource/User/{SERVICE_USER}").status_code == 404:
            call(
                client,
                "POST",
                "/api/resource/User",
                json={
                    "email": SERVICE_USER,
                    "first_name": "Aerora platform",
                    "send_welcome_email": 0,
                    "user_type": "System User",
                    "roles": roles,
                },
            )
        secret = call(
            client,
            "POST",
            "/api/method/frappe.core.doctype.user.user.generate_keys",
            data={"user": SERVICE_USER},
        )["message"]["api_secret"]
        key = call(client, "GET", f"/api/resource/User/{SERVICE_USER}")["data"]["api_key"]
    print("Enter these under Settings. They are shown once:")
    print(f"ERP_API_KEY={key}\nERP_API_SECRET={secret}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
