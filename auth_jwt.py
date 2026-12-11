"""JWT-based authentication for JobHunter.

Provides access/refresh tokens (HS256), HttpOnly cookie helpers, and a
sliding-window rate limiter for auth endpoints.
"""

from __future__ import annotations

import os
import secrets
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from fastapi import HTTPException, Request, Response, status
from jose import JWTError, jwt

# ── Configuration ────────────────────────────────────────────────────────────

_JWT_ALGORITHM = "HS256"
_ACCESS_TOKEN_COOKIE = "access_token"
_REFRESH_TOKEN_COOKIE = "refresh_token"

# Config is read lazily, NOT at import time: server.py loads .env from its
# lifespan hook, which runs after this module is imported. Reading env vars
# here at import silently ignored JWT_SECRET_KEY in .env (tokens broke on
# every restart) and crashed startup on a malformed integer override.
_generated_secret: str | None = None
_warned_missing_secret = False


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _env_bool(name: str) -> bool:
    return os.environ.get(name, "").lower() in ("1", "true", "yes", "on")


def _jwt_secret() -> str:
    global _generated_secret, _warned_missing_secret
    secret = os.environ.get("JWT_SECRET_KEY", "").strip()
    if secret:
        return secret
    if _generated_secret is None:
        _generated_secret = secrets.token_urlsafe(32)
    if not _warned_missing_secret:
        _warned_missing_secret = True
        import warnings

        warnings.warn(
            "JWT_SECRET_KEY is not set; using a random per-process secret. "
            "Set JWT_SECRET_KEY in production so tokens survive restarts.",
            RuntimeWarning,
            stacklevel=2,
        )
    return _generated_secret


def _access_token_minutes() -> int:
    return _env_int("JWT_ACCESS_TOKEN_MINUTES", 15)


def _refresh_token_days() -> int:
    return _env_int("JWT_REFRESH_TOKEN_DAYS", 7)


def _cookie_secure() -> bool:
    return _env_bool("JWT_COOKIE_SECURE")


def _cookie_samesite() -> str:
    """SameSite for auth cookies: "lax" (default, same-site/proxied
    frontends), or "none" for direct cross-origin API calls from
    another domain — which browsers only accept with Secure."""
    value = os.environ.get("JWT_COOKIE_SAMESITE", "lax").strip().lower()
    return value if value in ("lax", "strict", "none") else "lax"

# In-memory token blacklist (jti -> exp timestamp). In production this should
# be Redis-backed so it survives restarts and scales across workers.
_REVOKED_TOKENS: dict[str, int] = {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _encode(payload: dict[str, Any], expires_delta: timedelta) -> str:
    to_encode = dict(payload)
    to_encode.update(
        {
            "iat": int(_now().timestamp()),
            "exp": int((_now() + expires_delta).timestamp()),
            "jti": str(uuid4()),
        }
    )
    return jwt.encode(to_encode, _jwt_secret(), algorithm=_JWT_ALGORITHM)


def create_access_token(user_id: int, email: str, expires_minutes: int | None = None) -> str:
    """Issue a short-lived access token."""
    delta = timedelta(minutes=expires_minutes or _access_token_minutes())
    return _encode({"sub": str(user_id), "email": email, "type": "access"}, delta)


def create_refresh_token(user_id: int, expires_days: int | None = None) -> str:
    """Issue a long-lived refresh token."""
    delta = timedelta(days=expires_days or _refresh_token_days())
    return _encode({"sub": str(user_id), "type": "refresh"}, delta)


def decode_token(token: str) -> dict[str, Any] | None:
    """Verify and decode a JWT, returning its payload or None on failure."""
    try:
        payload = jwt.decode(token, _jwt_secret(), algorithms=[_JWT_ALGORITHM])
    except JWTError:
        return None
    jti = payload.get("jti")
    if jti and jti in _REVOKED_TOKENS:
        return None
    return payload


def revoke_token(jti: str, exp: int = 0) -> None:
    if not jti:
        return
    now_ts = int(time.time())
    if len(_REVOKED_TOKENS) > 10_000:
        expired = [k for k, v in _REVOKED_TOKENS.items() if v and v <= now_ts]
        for k in expired:
            _REVOKED_TOKENS.pop(k, None)
    _REVOKED_TOKENS[jti] = exp or (now_ts + _refresh_token_days() * 86_400)


# ── Rate limiter ─────────────────────────────────────────────────────────────


class _Window:
    __slots__ = ("count", "reset_at")

    def __init__(self, reset_at: float) -> None:
        self.count = 0
        self.reset_at = reset_at


class RateLimiter:
    """Fixed-window in-memory rate limiter keyed by identifier (e.g. IP).

    Thread-safe within a process (sync endpoints run in a threadpool);
    use Redis in multi-worker production.
    """

    def __init__(self, max_requests: int, window_seconds: int) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._buckets: dict[str, _Window] = defaultdict(lambda: _Window(0))
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            if len(self._buckets) > 10_000:
                stale = [k for k, b in self._buckets.items() if now >= b.reset_at]
                for k in stale:
                    self._buckets.pop(k, None)
            bucket = self._buckets[key]
            if now >= bucket.reset_at:
                bucket.count = 0
                bucket.reset_at = now + self.window_seconds
            if bucket.count >= self.max_requests:
                return False
            bucket.count += 1
            return True


# Auth endpoints: 5 requests per minute per IP. General API: 30 per minute.
AUTH_RATE_LIMITER = RateLimiter(max_requests=5, window_seconds=60)
API_RATE_LIMITER = RateLimiter(max_requests=30, window_seconds=60)


def _client_ip(request: Request) -> str:
    # Read lazily: JH_TRUST_PROXY may only appear once .env is loaded.
    if _env_bool("JH_TRUST_PROXY"):
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def require_rate_limit(request: Request, limiter: RateLimiter) -> None:
    """Call in auth endpoints to enforce rate limits; raises 429 on excess.

    Rate limiting is opt-in via JH_RATE_LIMIT_ENABLED=true so local dev and
    tests are not blocked by the sliding window.
    """
    if not _env_bool("JH_RATE_LIMIT_ENABLED"):
        return
    if not limiter.allow(_client_ip(request)):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Try again later.",
        )


# ── Cookie helpers ───────────────────────────────────────────────────────────


def set_auth_cookies(response: Response, access_token: str, refresh_token: str) -> None:
    """Set HttpOnly access + refresh token cookies."""
    samesite = _cookie_samesite()
    # SameSite=None is rejected by browsers without Secure.
    secure = _cookie_secure() or samesite == "none"
    response.set_cookie(
        _ACCESS_TOKEN_COOKIE,
        access_token,
        max_age=_access_token_minutes() * 60,
        httponly=True,
        secure=secure,
        samesite=samesite,
        path="/",
    )
    response.set_cookie(
        _REFRESH_TOKEN_COOKIE,
        refresh_token,
        max_age=(_refresh_token_days() * 86_400),
        httponly=True,
        secure=secure,
        samesite=samesite,
        path="/",
    )


def clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(_ACCESS_TOKEN_COOKIE, path="/")
    response.delete_cookie(_REFRESH_TOKEN_COOKIE, path="/")


def get_refresh_token_from_request(request: Request) -> str:
    return request.cookies.get(_REFRESH_TOKEN_COOKIE, "")
