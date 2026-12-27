"""Addresses that other people chose never lead into our own network."""

import asyncio
import http.server
import socket
import threading
import urllib.error

import aiohttp
import pytest

from src.config.settings import Settings
from src.utils import public_net
from src.utils.http import AsyncHTTPClient
from src.utils.public_net import NoRedirect, NotPublicError, check_public, public_opener

INSIDE = ["127.0.0.1", "10.0.0.5", "169.254.169.254", "172.18.0.2", "::1", "::ffff:10.0.0.5"]


def answers(ip):
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    return lambda *a, **k: [(family, socket.SOCK_STREAM, 6, "", (ip, 80))]


@pytest.fixture
def inside():
    """A server of our own that counts who reaches it."""
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            self.send_response(302 if self.path == "/away" else 200)
            self.send_header("Location", "http://169.254.169.254/")
            self.end_headers()
            self.wfile.write(b"x" * 100)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_port, seen
    server.shutdown()


@pytest.mark.parametrize(
    "url",
    ["http://127.0.0.1/", "http://[::1]/", "http://169.254.169.254/latest", "ftp://example.com/",
     "file:///etc/passwd", "http://example.com:6379/", "http://example.com:bad/", "nonsense"],
)  # fmt: skip
def test_an_address_that_shows_it_is_wrong(url):
    with pytest.raises(NotPublicError):
        check_public(url)


def test_an_ordinary_address():
    check_public("https://example.com/page")
    check_public("http://8.8.8.8/")


@pytest.mark.parametrize("ip", INSIDE)
def test_a_name_that_leads_inside_is_not_connected_to(monkeypatch, ip, inside):
    port, seen = inside
    monkeypatch.setattr(public_net.socket, "getaddrinfo", answers(ip))
    for scheme in ("http", "https"):
        with pytest.raises(urllib.error.URLError, match="not a public address"):
            public_opener().open(f"{scheme}://example.com:{port}/", timeout=2)
    assert not seen


def test_a_redirect_is_not_followed(monkeypatch, inside):
    port, seen = inside
    monkeypatch.setattr(public_net, "is_public", lambda ip: ip == "127.0.0.1")
    with pytest.raises(urllib.error.HTTPError) as answer:
        public_opener(NoRedirect).open(f"http://127.0.0.1:{port}/away", timeout=2)
    assert answer.value.code == 302 and seen == ["/away"]


async def test_the_page_reader_stays_outside(monkeypatch, inside):
    port, seen = inside
    async with AsyncHTTPClient(max_retries=1) as client:
        with pytest.raises(NotPublicError):
            await client.get("http://127.0.0.1/")
        monkeypatch.setattr(socket, "getaddrinfo", answers("10.0.0.5"))
        with pytest.raises((aiohttp.ClientError, NotPublicError, asyncio.TimeoutError)):
            await client.get("http://example.com/")
    assert not seen


async def test_the_page_reader_checks_where_a_redirect_leads(monkeypatch, inside):
    port, seen = inside
    # Let the first address through, as if it were a public server.
    monkeypatch.setattr(
        "src.utils.http.check_public",
        lambda url: None if f":{port}/" in url else check_public(url),
    )
    async with AsyncHTTPClient(max_retries=1) as client:
        assert await client.get_text(f"http://127.0.0.1:{port}/page") == "x" * 100
        with pytest.raises(NotPublicError):
            await client.get(f"http://127.0.0.1:{port}/away")
    assert seen == ["/page", "/away"]


@pytest.mark.parametrize(
    ("env", "key", "ok"),
    [("production", "change-me", False), ("production", "short", False),
     ("production", "k" * 40, True), ("development", "change-me", True)],
)  # fmt: skip
def test_a_live_server_needs_a_real_secret(env, key, ok):
    settings = Settings(APP_ENV=env, SECRET_KEY=key)
    if ok:
        settings.refuse_weak_secrets()
    else:
        with pytest.raises(RuntimeError):
            settings.refuse_weak_secrets()
