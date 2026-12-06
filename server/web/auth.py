"""Single-password login with an HMAC-signed session cookie (stdlib only).

The password is stored only as an scrypt hash (APP_PASSWORD_HASH). Create one with
    docker compose run --rm web python app.py hash-password
Sessions are signed with SESSION_SECRET and with the password hash, so changing
the password logs every device out.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Optional
from urllib.parse import urlsplit

COOKIE_NAME = "coop_session"

# scrypt cost: 2^15 * 8 * 128 B = 32 MiB per check; ~0.1 s on a small server.
_N, _R, _P = 2**15, 8, 1
_MAXMEM = 64 * 1024 * 1024


def _b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def hash_password(password: str) -> str:
    """Format: scrypt:N:r:p:salt:hash (no '$', so it is safe in a compose .env file)."""
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, maxmem=_MAXMEM, dklen=32)
    return f"scrypt:{_N}:{_R}:{_P}:{_b64e(salt)}:{_b64e(dk)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, dk = stored.split(":")
        if algo != "scrypt":
            return False
        expected = _b64d(dk)
        got = hashlib.scrypt(password.encode(), salt=_b64d(salt), n=int(n), r=int(r), p=int(p),
                             maxmem=_MAXMEM, dklen=len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, expected)


def is_valid_hash(stored: str) -> bool:
    parts = stored.split(":")
    return len(parts) == 6 and parts[0] == "scrypt"


class Sessions:
    def __init__(self, secret: str, password_hash: str, max_age_s: int) -> None:
        self._key = hmac.new(secret.encode(), password_hash.encode(), hashlib.sha256).digest()
        self.max_age_s = max_age_s

    def _sig(self, body: str) -> str:
        return _b64e(hmac.new(self._key, body.encode(), hashlib.sha256).digest())

    def issue(self, now: Optional[float] = None) -> str:
        now = time.time() if now is None else now
        body = _b64e(json.dumps({"exp": int(now) + self.max_age_s, "n": secrets.token_hex(8)}).encode())
        return f"{body}.{self._sig(body)}"

    def valid(self, token: Optional[str], now: Optional[float] = None) -> bool:
        if not token or "." not in token:
            return False
        body, sig = token.rsplit(".", 1)
        if not hmac.compare_digest(sig, self._sig(body)):
            return False
        try:
            exp = json.loads(_b64d(body))["exp"]
        except (ValueError, KeyError, TypeError):
            return False
        return (time.time() if now is None else now) < exp


class LoginThrottle:
    """Per-client lockout: MAX_FAILURES within WINDOW_S locks that client for LOCK_S."""

    MAX_FAILURES = 5
    WINDOW_S = 15 * 60
    LOCK_S = 15 * 60

    def __init__(self) -> None:
        self._fails: dict[str, list[float]] = {}
        self._locked_until: dict[str, float] = {}

    def locked_for(self, key: str, now: Optional[float] = None) -> float:
        now = time.time() if now is None else now
        return max(0.0, self._locked_until.get(key, 0.0) - now)

    def failure(self, key: str, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        recent = [t for t in self._fails.get(key, []) if now - t < self.WINDOW_S]
        recent.append(now)
        self._fails[key] = recent
        if len(recent) >= self.MAX_FAILURES:
            self._locked_until[key] = now + self.LOCK_S
            self._fails[key] = []

    def success(self, key: str) -> None:
        self._fails.pop(key, None)
        self._locked_until.pop(key, None)


def same_origin(origin: Optional[str], host: Optional[str]) -> bool:
    """Browsers send Origin on cross-site POSTs and WebSocket handshakes.
    A missing Origin (curl, some same-origin GETs) is allowed; a foreign one is not."""
    if not origin:
        return True
    if origin == "null" or not host:
        return False
    return urlsplit(origin).netloc.lower() == host.lower()
