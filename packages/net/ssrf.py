"""Fail-closed SSRF guardrails shared across core API and apps/agent_service."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse


def _is_public_ip(raw_ip: str) -> bool:
    ip = ipaddress.ip_address(raw_ip)
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def is_safe_public_host(raw_host: str) -> bool:
    """Return True iff host resolves exclusively to public, routable IP addresses.

    Fails CLOSED on DNS errors, private/loopback/link-local/IMDS IPs, or local suffixes.
    """
    host = (raw_host or "").strip().lower().rstrip(".")
    if not host:
        return False
    if host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"} or host.endswith(
        (".local", ".internal", ".localhost")
    ):
        return False
    try:
        return _is_public_ip(host)
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    if not infos:
        return False
    for info in infos:
        addr = info[4][0]
        try:
            if not _is_public_ip(addr):
                return False
        except ValueError:
            return False
    return True


def is_safe_public_url(raw_url: str) -> bool:
    """SSRF guardrail: only allow http/https URLs pointing to public hosts (fail-closed)."""
    try:
        parsed = urlparse(raw_url)
    except Exception:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    return is_safe_public_host(parsed.hostname)
