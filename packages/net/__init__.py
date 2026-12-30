"""Shared zero-DB networking & SSRF safety utilities."""

from packages.net.ssrf import is_safe_public_host, is_safe_public_url

__all__ = ["is_safe_public_host", "is_safe_public_url"]
