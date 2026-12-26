"""Opening addresses that other people chose, without reaching our own network.

A name is resolved once, every address it has must be public, and the connection
goes to one of those very addresses. A name that changes its answer in between
therefore gains nothing.
"""

from __future__ import annotations

import http.client
import ipaddress
import socket
import urllib.request
from urllib.parse import urlparse

from aiohttp.resolver import ThreadedResolver


class NotPublicError(OSError):
    """The address leads into a private network, or is not an ordinary web address."""


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.partition("%")[0])
    return ip.is_global and not ip.is_multicast


def check_public(url: str) -> None:
    """Refuse what can be seen from the address alone. The rest is seen on connecting."""
    try:
        parsed = urlparse(url)
        usual = parsed.scheme in ("http", "https") and parsed.port in (None, 80, 443)
    except ValueError:
        usual = False
    if not usual or not parsed.hostname:
        raise NotPublicError(f"{url} is not an ordinary web address")
    try:
        literal = is_public(parsed.hostname)
    except ValueError:
        return
    if not literal:
        raise NotPublicError(f"{url} is not a public address")


class PublicOnly(ThreadedResolver):
    """For aiohttp, which does not ask a resolver about bare numbers: use ``check_public`` too."""

    async def resolve(self, host, port=0, family=socket.AF_INET):
        found = await super().resolve(host, port, family)
        if any(not is_public(r["host"]) for r in found):
            raise NotPublicError(f"{host} is not a public address")
        return found


def _connect(address, timeout=None, source_address=None):
    host, port = address
    found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not found or any(not is_public(info[4][0]) for info in found):
        raise NotPublicError(f"{host} is not a public address")
    problem: OSError | None = None
    for info in found:
        try:
            return socket.create_connection(info[4][:2], timeout, source_address)
        except OSError as exc:
            problem = exc
    raise problem or OSError(f"{host} could not be reached")


class _Http(http.client.HTTPConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _connect


class _Https(http.client.HTTPSConnection):
    # The certificate is still checked against the name, not the number.
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _connect


class _HttpHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_Http, req)


class _HttpsHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_Https, req)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def public_opener(*handlers) -> urllib.request.OpenerDirector:
    """A ``urllib`` opener that connects to public addresses only."""
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _HttpHandler, _HttpsHandler, *handlers
    )
