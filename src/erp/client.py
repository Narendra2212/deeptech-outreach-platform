"""A small client for ERPNext's REST API."""

from __future__ import annotations

import asyncio
import html
import json
import re
from datetime import date
from typing import Any
from urllib.parse import quote

import httpx

from src.config.settings import Settings


class ErpError(RuntimeError):
    """ERPNext refused a request. The message is ERPNext's own."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


class ErpNotConfiguredError(ErpError):
    """No ERPNext connection has been set up."""


class ErpUnavailableError(ErpError):
    """ERPNext could not be reached, or did not answer. The outcome is unknown."""


_ROLLED_BACK = re.compile(r"try restarting transaction|deadlock found", re.IGNORECASE)


def _message(reply: httpx.Response) -> str:
    """The human part of a Frappe error, without its markup or traceback."""
    try:
        body = reply.json()
    except ValueError:
        return f"ERPNext answered HTTP {reply.status_code}"
    texts = []
    try:
        for raw in json.loads(body.get("_server_messages") or "[]"):
            texts.append(json.loads(raw).get("message", ""))
    except (ValueError, AttributeError, TypeError):
        pass
    if not any(texts):
        texts = [str(body.get("exception") or body.get("message") or "").split(":", 1)[-1]]
    text = re.sub(r"<[^>]+>", "", "; ".join(t for t in texts if t))
    text = html.unescape(text).strip()
    return text[:1000] or f"ERPNext answered HTTP {reply.status_code}"


class ErpClient:
    def __init__(self, base_url: str, key: str, secret: str, *, timeout: float = 60):
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"token {key}:{secret}", "Accept": "application/json"},
            timeout=timeout,
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> ErpClient:
        if not (settings.erp_base_url and settings.erp_api_key and settings.erp_api_secret):
            raise ErpNotConfiguredError("ERPNext is not connected. Add its details under Settings.")
        return cls(settings.erp_base_url, settings.erp_api_key, settings.erp_api_secret)

    async def __aenter__(self) -> ErpClient:
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self._http.aclose()

    async def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        """Make a request, repeating it only when ERPNext says it was rolled back.

        Two requests touching the same counter can collide in its database. The
        loser is undone completely, so repeating that one is safe. A request
        whose outcome is unknown is never repeated here.
        """
        for pause in (0.2, 0.6, 1.5):
            try:
                return await self._once(method, path, **kwargs)
            except ErpError as exc:
                if not _ROLLED_BACK.search(str(exc)):
                    raise
            await asyncio.sleep(pause)
        return await self._once(method, path, **kwargs)

    async def _once(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            reply = await self._http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise ErpUnavailableError(f"ERPNext did not answer ({type(exc).__name__})") from exc
        if reply.status_code in (502, 503, 504):
            raise ErpUnavailableError(f"ERPNext did not answer (HTTP {reply.status_code})")
        if reply.status_code >= 400:
            raise ErpError(_message(reply), reply.status_code)
        try:
            return json.loads(reply.text)
        except ValueError as exc:
            raise ErpUnavailableError("ERPNext sent something that is not JSON") from exc

    @staticmethod
    def _path(doctype: str, name: str | None = None) -> str:
        path = f"/api/resource/{quote(doctype, safe='')}"
        return path if name is None else f"{path}/{quote(name, safe='')}"

    async def get(self, doctype: str, name: str) -> dict[str, Any]:
        return (await self._call("GET", self._path(doctype, name)))["data"]

    async def list(
        self,
        doctype: str,
        *,
        fields: list[str],
        filters: list | None = None,
        order_by: str = "modified desc",
        limit: int = 100,
        start: int = 0,
    ) -> list[dict[str, Any]]:
        params = {
            "fields": json.dumps(fields),
            "filters": json.dumps(filters or []),
            "order_by": order_by,
            "limit_page_length": limit,
            "limit_start": start,
        }
        return (await self._call("GET", self._path(doctype), params=params))["data"]

    async def insert(self, doctype: str, doc: dict[str, Any]) -> dict[str, Any]:
        return (await self._call("POST", self._path(doctype), json=doc))["data"]

    async def update(self, doctype: str, name: str, values: dict[str, Any]) -> dict[str, Any]:
        return (await self._call("PUT", self._path(doctype, name), json=values))["data"]

    async def delete(self, doctype: str, name: str) -> None:
        await self._call("DELETE", self._path(doctype, name))

    async def submit(self, doc: dict[str, Any]) -> dict[str, Any]:
        """Submit a document exactly as given.

        ERPNext refuses if the stored copy was modified after this one was
        read, which closes the gap between checking a document and submitting it.
        """
        return await self.method("frappe.client.submit", doc=json.dumps(doc))

    async def method(self, name: str, **params: Any) -> Any:
        return (await self._call("POST", f"/api/method/{name}", data=params)).get("message")

    async def fiscal_year(self, day: date) -> dict[str, Any] | None:
        """The financial year a day falls in, with its first and last day."""
        rows = await self.list(
            "Fiscal Year",
            fields=["name", "year_start_date", "year_end_date"],
            filters=[["year_start_date", "<=", str(day)], ["year_end_date", ">=", str(day)]],
            limit=1,
        )
        return rows[0] if rows else None

    async def report(self, name: str, filters: dict[str, Any]) -> dict[str, Any]:
        return await self.method(
            "frappe.desk.query_report.run",
            report_name=name,
            filters=json.dumps(filters),
            ignore_prepared_report="1",
        )
