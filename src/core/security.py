"""Password hashing and session tokens. Standard library only."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

# RFC 7914 interactive parameters, doubled: ~32 MiB and tens of milliseconds.
_N, _R, _P = 2**15, 8, 1
_MAXMEM = 128 * _N * _R * 2

MIN_PASSWORD_LENGTH = 12


def hash_password(password: str) -> str:
    """Salted scrypt hash, with its parameters so they can be raised later."""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, maxmem=_MAXMEM)
    encoded = [base64.b64encode(part).decode() for part in (salt, digest)]
    return f"scrypt${_N}${_R}${_P}${encoded[0]}${encoded[1]}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(
            password.encode(),
            salt=base64.b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            maxmem=128 * int(n) * int(r) * 2,
        )
    except ValueError:
        return False
    return hmac.compare_digest(actual, expected)


#: Verified against when the account does not exist, so a missing user takes as
#: long to reject as a wrong password and cannot be told apart by timing.
DUMMY_HASH = hash_password(secrets.token_urlsafe(24))


def new_token() -> tuple[str, str]:
    """A bearer token and the hash to store. The token itself is never stored."""
    token = secrets.token_urlsafe(32)
    return token, token_hash(token)


def token_hash(token: str) -> str:
    # A plain hash suffices: the input is 256 bits of randomness, not a password.
    return hashlib.sha256(token.encode()).hexdigest()
