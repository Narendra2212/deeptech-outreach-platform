"""HTTP client for the standalone Content Studio microservice (apps/content_studio).

Used by Core Platform when ``CONTENT_STUDIO_MODE=external`` so Core API can open
Studio sessions and check Studio health without importing or writing Studio tables.
"""

from __future__ import annotations

import os

import httpx

from src.platform.errors import ExternalServiceError


class HttpContentStudioClient:
    """Bounded-timeout HTTP client for apps/content_studio."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        service_token: str | None = None,
        timeout_s: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = (
            base_url or os.getenv("CONTENT_STUDIO_URL", "http://content-studio:8200")
        ).rstrip("/")
        self._token = (
            service_token if service_token is not None else os.getenv("AGENT_SERVICE_TOKEN", "")
        )
        self._timeout_s = timeout_s
        self._transport = transport

    def _headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self._token:
            headers["X-Service-Token"] = self._token
        return headers

    async def is_healthy(self) -> bool:
        try:
            async with httpx.AsyncClient(
                timeout=min(self._timeout_s, 3.0), transport=self._transport
            ) as client:
                resp = await client.get(f"{self._base_url}/livez")
                return resp.status_code == 200
        except Exception:  # noqa: BLE001
            return False

    async def open_session(
        self,
        *,
        email: str,
        name: str,
        role: str,
        platform_user_id: int | None,
        platform_session_id: int | None,
        client_ip: str = "",
        user_agent: str = "",
    ) -> str:
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout_s, transport=self._transport
            ) as client:
                resp = await client.post(
                    f"{self._base_url}/internal/studio/sessions",
                    headers=self._headers(),
                    json={
                        "email": email,
                        "name": name,
                        "role": role,
                        "platform_user_id": platform_user_id,
                        "platform_session_id": platform_session_id,
                        "client_ip": client_ip,
                        "user_agent": user_agent[:200],
                    },
                )
                resp.raise_for_status()
                token = str(resp.json().get("token") or "")
                if not token:
                    raise ExternalServiceError("Content Studio returned an empty session token.")
                return token
        except ExternalServiceError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ExternalServiceError(
                f"Content Studio service unavailable at {self._base_url}: {exc}"
            ) from exc
