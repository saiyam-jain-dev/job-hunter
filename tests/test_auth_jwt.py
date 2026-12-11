"""JWT auth tests: token roundtrip/expiry/tamper/revocation, refresh
rotation and type confusion over the ``client`` fixture, cookie flags,
and the in-memory rate limiter.

Contracts exercised here are the stable ones in ``auth_jwt``:
``create_access_token`` / ``create_refresh_token`` / ``decode_token`` /
``revoke_token`` / ``RateLimiter`` / ``require_rate_limit``.
"""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import auth_jwt


def _signup(client, email="jwt-user@acme.com", password="supersafe123"):
    response = client.post(
        "/api/auth/signup",
        json={"email": email, "password": password, "name": "Jwt User"},
    )
    assert response.status_code == 200, response.text
    return response


# ── Token encode/decode ──────────────────────────────────────────────────────


def test_access_token_roundtrip():
    token = auth_jwt.create_access_token(7, "user@acme.com")

    payload = auth_jwt.decode_token(token)

    assert payload is not None
    assert payload["sub"] == "7"
    assert payload["type"] == "access"
    assert payload["exp"] > payload["iat"]


def test_expired_access_token_decodes_to_none():
    token = auth_jwt.create_access_token(7, "user@acme.com", expires_minutes=-1)

    assert auth_jwt.decode_token(token) is None


def test_tampered_and_garbage_tokens_decode_to_none():
    token = auth_jwt.create_access_token(7, "user@acme.com")
    replacement = "AA" if token[-2:] != "AA" else "BB"
    tampered = token[:-2] + replacement

    assert tampered != token
    assert auth_jwt.decode_token(tampered) is None
    assert auth_jwt.decode_token("not-a-jwt") is None
    assert auth_jwt.decode_token("aaa.bbb.ccc") is None
    assert auth_jwt.decode_token("") is None


def test_refresh_token_payload_type_is_refresh():
    token = auth_jwt.create_refresh_token(7)

    payload = auth_jwt.decode_token(token)

    assert payload is not None
    assert payload["sub"] == "7"
    assert payload["type"] == "refresh"


def test_revoked_token_decodes_to_none():
    token = auth_jwt.create_access_token(7, "user@acme.com")
    payload = auth_jwt.decode_token(token)
    assert payload is not None

    auth_jwt.revoke_token(payload["jti"], payload["exp"])

    assert auth_jwt.decode_token(token) is None


# ── HTTP behaviour via the client fixture ────────────────────────────────────


def test_refresh_token_as_access_cookie_is_rejected_by_me(client):
    _signup(client)
    refresh_token = client.cookies.get("refresh_token")
    assert refresh_token

    # Access path requires type == "access": a refresh token presented as
    # the access_token cookie must not authenticate. Clear first so no
    # other cookie (e.g. a legacy session) can mask the type check.
    client.cookies.clear()
    client.cookies.set("access_token", refresh_token)

    response = client.get("/api/auth/me")

    assert response.status_code == 200
    assert response.json() == {"user": None}


def test_refresh_rotation_revokes_old_refresh_token(client):
    _signup(client)
    old_refresh = client.cookies.get("refresh_token")
    assert old_refresh

    response = client.post("/api/auth/refresh")
    assert response.status_code == 200, response.text

    new_refresh = client.cookies.get("refresh_token")
    assert new_refresh
    assert new_refresh != old_refresh

    # Replaying the rotated-out refresh cookie must be rejected (revoked).
    # Clear first: setting over the live jar would leave the newer
    # refresh_token (stored under the testserver domain) alongside the
    # manually set one, and the server could receive the new token instead.
    client.cookies.clear()
    client.cookies.set("refresh_token", old_refresh)
    replay = client.post("/api/auth/refresh")

    assert replay.status_code == 401


def test_auth_cookie_flags(client):
    response = _signup(client)

    headers = response.headers
    get_list = getattr(headers, "get_list", None)
    if callable(get_list):
        set_cookie_headers = get_list("set-cookie")
    else:
        single = headers.get("set-cookie", "")
        set_cookie_headers = [single] if single else []

    access_headers = [
        value for value in set_cookie_headers if value.startswith("access_token=")
    ]
    assert access_headers, set_cookie_headers

    lowered = access_headers[0].lower()
    assert "httponly" in lowered
    assert "samesite=lax" in lowered


def test_cookie_samesite_none_forces_secure(monkeypatch):
    from fastapi import Response

    monkeypatch.setenv("JWT_COOKIE_SAMESITE", "none")
    monkeypatch.delenv("JWT_COOKIE_SECURE", raising=False)
    assert auth_jwt._cookie_samesite() == "none"

    response = Response()
    auth_jwt.set_auth_cookies(response, "access", "refresh")
    lowered = " ".join(
        value.decode("latin-1") for key, value in response.raw_headers if key == b"set-cookie"
    ).lower()
    assert "samesite=none" in lowered
    assert "secure" in lowered  # browsers require Secure with SameSite=None

    monkeypatch.setenv("JWT_COOKIE_SAMESITE", "bogus")
    assert auth_jwt._cookie_samesite() == "lax"


# ── Rate limiter ─────────────────────────────────────────────────────────────


def test_rate_limiter_allows_up_to_max_then_blocks_and_resets(monkeypatch):
    # Deterministic clock: patch time.time in the auth_jwt module namespace.
    now = [1000.0]
    monkeypatch.setattr(auth_jwt.time, "time", lambda: now[0])

    limiter = auth_jwt.RateLimiter(max_requests=3, window_seconds=60)

    assert limiter.allow("1.2.3.4") is True
    assert limiter.allow("1.2.3.4") is True
    assert limiter.allow("1.2.3.4") is True
    assert limiter.allow("1.2.3.4") is False

    # A different key has its own bucket and is unaffected.
    assert limiter.allow("5.6.7.8") is True

    # Still inside the window for the original key.
    now[0] += 30
    assert limiter.allow("1.2.3.4") is False

    # Past the window the bucket resets.
    now[0] += 31
    assert limiter.allow("1.2.3.4") is True


def _fake_request():
    return SimpleNamespace(
        headers={},
        client=SimpleNamespace(host="1.2.3.4"),
    )


def test_require_rate_limit_disabled_by_default(monkeypatch):
    monkeypatch.delenv("JH_RATE_LIMIT_ENABLED", raising=False)
    monkeypatch.delenv("JH_TRUST_PROXY", raising=False)

    limiter = auth_jwt.RateLimiter(max_requests=2, window_seconds=60)
    request = _fake_request()

    # Far more calls than the limiter would allow: none raise while disabled.
    for _ in range(10):
        auth_jwt.require_rate_limit(request, limiter)


def test_require_rate_limit_enabled_raises_429(monkeypatch):
    monkeypatch.setenv("JH_RATE_LIMIT_ENABLED", "true")
    monkeypatch.delenv("JH_TRUST_PROXY", raising=False)

    limiter = auth_jwt.RateLimiter(max_requests=2, window_seconds=60)
    request = _fake_request()

    auth_jwt.require_rate_limit(request, limiter)
    auth_jwt.require_rate_limit(request, limiter)

    with pytest.raises(HTTPException) as excinfo:
        auth_jwt.require_rate_limit(request, limiter)

    assert excinfo.value.status_code == 429
