"""Password hashing and session tokens. Standard library only."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import struct
import time

# RFC 7914 interactive parameters, doubled: ~32 MiB and tens of milliseconds.
_N, _R, _P = 2**15, 8, 1
_MAXMEM = 128 * _N * _R * 2

MIN_PASSWORD_LENGTH = 12


#: Runs people type because a rule asked for length.
_RUNS = ("abcdefghijklmnopqrstuvwxyz", "qwertyuiopasdfghjklzxcvbnm", "01234567890123456789")
_COMMON = ("password", "passw0rd", "letmein", "welcome", "qwerty", "iloveyou", "administrator")


def check_password(password: str, *about: str) -> None:
    """Refuse what is guessed first. ``about`` is what others know of the person."""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters")
    plain = password.casefold()
    if len(set(plain)) < 6:
        raise ValueError("Use more different characters in the password")
    left = plain
    known = {w for text in about for w in re.split(r"[^\w]+", text.casefold()) if len(w) > 3}
    for word in sorted((*known, *_COMMON, *_RUNS), key=len, reverse=True):
        left = left.replace(word, "")
    for run in _RUNS:
        for size in range(10, 4, -1):
            for at in range(len(run) - size + 1):
                left = left.replace(run[at : at + size], "")
    if len(left) < MIN_PASSWORD_LENGTH // 2:
        raise ValueError(
            "That password is easy to guess. Use a few unrelated words, without your name, "
            "your email address or common passwords."
        )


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


# -- one-time codes from an authenticator app (RFC 6238) -------------------------

STEP = 30
RECOVERY_CODES = 10


def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def totp(secret: str, step: int) -> str:
    digest = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    at = digest[-1] & 15
    number = struct.unpack(">I", digest[at : at + 4])[0] & 0x7FFFFFFF
    return f"{number % 1_000_000:06d}"


def totp_step(secret: str, code: str, after: int | None, now: float | None = None) -> int | None:
    """The time step a code belongs to. ``after`` is the last one used, never again accepted.

    One step either way is allowed, for a phone whose clock is a little off.
    """
    current = int((now or time.time()) // STEP)
    for step in (current, current - 1, current + 1):
        if (after is None or step > after) and hmac.compare_digest(
            totp(secret, step).encode(), code.encode()
        ):
            return step
    return None


def new_recovery_codes() -> list[str]:
    raw = [secrets.token_hex(8) for _ in range(RECOVERY_CODES)]
    return ["-".join(c[i : i + 4] for i in range(0, 16, 4)) for c in raw]


def recovery_hash(code: str) -> str:
    # 64 random bits, tried at most five times before a lock; a plain hash is enough.
    return token_hash(re.sub(r"[^0-9a-f]", "", code.lower()))
