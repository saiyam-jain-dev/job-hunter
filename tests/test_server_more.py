"""Additional server.py coverage: admin gating, response hygiene,
security headers, precomputed experience filtering, and .env parsing."""

import os

import db
import server
from tests.helpers import insert_source, make_job


def _signup(client, email="user@acme.com", password="supersafe123", name="User"):
    response = client.post(
        "/api/auth/signup", json={"email": email, "password": password, "name": name}
    )
    assert response.status_code == 200, response.text
    return response.json()["user"]


def _add_job(**overrides):
    job_id = overrides.pop("id")
    conn = db.get_conn()
    try:
        source_id = insert_source(conn, platform=overrides.get("platform", "test"), slug=job_id.replace(":", "-"))
        db.bulk_upsert_jobs(conn, source_id, [make_job(job_id, **overrides)])
        conn.commit()
    finally:
        conn.close()


# ── Admin gating for sync / sources ──────────────────────────────────────────


def test_sync_and_sources_are_admin_gated(client, monkeypatch):
    from fastapi.testclient import TestClient

    # Avoid kicking off a real background sync during the test; the gate
    # itself (200 vs 403) is what is under test here.
    monkeypatch.setattr(server, "start_sync", lambda *args, **kwargs: True)

    first = _signup(client, email="admin@acme.com")
    assert first["is_admin"] is True

    # First user (admin) passes the gate.
    assert client.post("/api/sync").status_code == 200
    # A URL the detector rejects (loopback) yields 400, not 403, for admin.
    sources_resp = client.post("/api/sources", json={"url": "http://127.0.0.1/jobs"})
    assert sources_resp.status_code != 403
    assert sources_resp.status_code == 400
    # Nonexistent source id: passes the gate, then 404s in the handler
    # (no network sync is attempted for a missing source).
    assert client.post("/api/sources/999999/sync").status_code != 403

    # Second user (non-admin) is rejected with 403 on all three endpoints.
    other = TestClient(server.app)
    second = other.post(
        "/api/auth/signup",
        json={"email": "second@acme.com", "password": "supersafe123", "name": "Second"},
    ).json()["user"]
    assert second["is_admin"] is False
    assert other.post("/api/sync").status_code == 403
    assert other.post("/api/sources", json={"url": "http://127.0.0.1/jobs"}).status_code == 403
    assert other.post("/api/sources/1/sync").status_code == 403


def test_sync_stream_requires_auth(client):
    assert client.get("/api/sync/stream").status_code == 401


# ── Response hygiene ─────────────────────────────────────────────────────────


def test_job_list_item_omits_internal_fields(client):
    _add_job(id="test:more:internal", posted_at=db.utc_iso())
    data = client.get("/api/jobs").json()
    assert data["total"] == 1
    item = data["items"][0]
    assert "content_hash" not in item
    assert "source_id" not in item
    assert "is_active" not in item
    # fetched_at is intentionally kept (the frontend may display it).
    assert item["fetched_at"]


def test_get_resume_strips_raw_fields(client):
    assert client.post("/api/auth/signup", json={"email": "jane@acme.com", "password": "supersecret"}).status_code == 200
    raw_text = """Jane Doe
jane@acme.com
Skills: Python, Django
Experience:
- Built APIs with Python
"""
    upload = client.post("/api/resume", data={"text": raw_text, "provider": "local"})
    assert upload.status_code == 200

    resume = client.get("/api/resume").json()["resume"]
    assert resume is not None
    assert resume["id"] == upload.json()["id"]
    assert resume["parsed"]["name"] == "Jane Doe"
    assert resume["parsed"]["email"] == "jane@acme.com"
    assert "raw_text" not in resume
    assert "parsed_json" not in resume


def test_security_headers_on_stats(client):
    response = client.get("/api/stats")
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "same-origin"
    assert response.headers["content-security-policy"] == (
        "default-src 'self'; script-src 'self'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"
    )


def test_configured_admin_username_and_hidden_providers(isolated_db, monkeypatch):
    from fastapi.testclient import TestClient

    import server

    async def _noop_scheduler():
        return None

    monkeypatch.setattr(server, "daily_scheduler_loop", _noop_scheduler)
    monkeypatch.setattr(server, "_load_env_sources", lambda: None)
    monkeypatch.setenv("JH_ADMIN_USERNAME", "owneradmin")
    monkeypatch.setenv("JH_ADMIN_PASSWORD", "owner-secret-123")

    with TestClient(server.app) as c:
        # Legacy user_id IS NULL resume must never leak to anonymous visitors.
        conn = isolated_db.get_conn()
        try:
            conn.execute(
                "INSERT INTO resumes (filename, raw_text, parsed_json, updated_at, user_id) VALUES (?, ?, ?, ?, NULL)",
                ("secret.pdf", "secret", '{"name": "Owner"}', "2026-01-01T00:00:00Z"),
            )
            conn.commit()
        finally:
            conn.close()
        assert c.get("/api/resume").json()["resume"] is None

        # Anonymous /api/stats must hide configured LLM providers.
        assert c.get("/api/stats").json()["providers"] == []

        # Regular signup is NOT admin when JH_ADMIN_USERNAME is configured.
        signup = c.post("/api/auth/signup", json={"email": "visitor@acme.com", "password": "supersecret"})
        assert signup.status_code == 200
        assert signup.json()["user"]["is_admin"] is False
        assert c.get("/api/stats").json()["providers"] == []
        assert c.post("/api/sync").status_code == 403

        # Admin can log in with plain username + password and see providers.
        c.cookies.clear()
        login = c.post("/api/auth/login", json={"email": "owneradmin", "password": "owner-secret-123"})
        assert login.status_code == 200
        assert login.json()["user"]["is_admin"] is True
        assert len(c.get("/api/stats").json()["providers"]) > 0


# ── Experience filtering via precomputed columns ─────────────────────────────


def test_numeric_experience_filter_uses_precomputed_years(client):
    _add_job(
        id="test:more:exp-range",
        title="Software Engineer",
        experience="3-5 years",
        posted_at=db.utc_iso(),
    )

    # Overlapping range matches; disjoint range does not.
    match = client.get("/api/jobs", params={"experience": "2-5 years"}).json()
    assert [item["id"] for item in match["items"]] == ["test:more:exp-range"]

    no_match = client.get("/api/jobs", params={"experience": "6-8 years"}).json()
    assert no_match["items"] == []


def test_senior_tier_filter_still_works(client):
    _add_job(
        id="test:more:senior",
        title="Senior Software Engineer",
        experience="6+ years",
        posted_at=db.utc_iso(),
    )
    _add_job(
        id="test:more:junior",
        title="Junior Software Engineer",
        experience="0-2 years",
        posted_at=db.utc_iso(),
    )

    result = client.get("/api/jobs", params={"experience": "senior"}).json()
    assert [item["id"] for item in result["items"]] == ["test:more:senior"]


def test_matches_experience_unit_semantics():
    # NULL legacy columns: tiers fall back to the title only.
    assert server._matches_experience(None, None, "Senior Engineer", "senior") == 1
    assert server._matches_experience(None, None, "Software Engineer", "senior") == 0
    # Precomputed range: numeric overlap logic.
    assert server._matches_experience(3, 5, "Software Engineer", "2-5 years") == 1
    assert server._matches_experience(3, 5, "Software Engineer", "6-8 years") == 0
    # Processed-but-unparseable (-1/-1) + numeric target: no match.
    assert server._matches_experience(-1, -1, "Software Engineer", "2-5 years") == 0


# ── .env parser ──────────────────────────────────────────────────────────────


def test_load_env_sources_parser(tmp_path, monkeypatch):
    keys = [
        "JH_TEST_MORE_PLAIN",
        "JH_TEST_MORE_EXPORTED",
        "JH_TEST_MORE_DOUBLE",
        "JH_TEST_MORE_SINGLE",
        "JH_TEST_MORE_INLINE",
        "JH_TEST_MORE_HASHNOSPACE",
        "JH_TEST_MORE_SPACED",
        "JH_TEST_MORE_MISMATCH",
        "JH_TEST_MORE_EXPORT_QUOTED",
        "JH_TEST_MORE_EXISTING",
    ]
    for key in keys:
        monkeypatch.delenv(key, raising=False)
    # Never-overwrite-existing-env behaviour.
    monkeypatch.setenv("JH_TEST_MORE_EXISTING", "from_env")

    (tmp_path / ".env").write_text(
        "\n".join(
            [
                "# a comment line",
                "JH_TEST_MORE_PLAIN=plain",
                "export JH_TEST_MORE_EXPORTED=exported",
                'JH_TEST_MORE_DOUBLE="quoted value # kept"',
                "JH_TEST_MORE_SINGLE='single # kept'",
                "JH_TEST_MORE_INLINE=value # comment",
                "JH_TEST_MORE_HASHNOSPACE=value#kept",
                "JH_TEST_MORE_SPACED =   spaced value  ",
                "JH_TEST_MORE_MISMATCH=\"not stripped'",
                'export JH_TEST_MORE_EXPORT_QUOTED="exported quoted"',
                "JH_TEST_MORE_EXISTING=from_file",
                "",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(server, "BASE_DIR", tmp_path)

    try:
        server._load_env_sources()
        assert os.environ["JH_TEST_MORE_PLAIN"] == "plain"
        assert os.environ["JH_TEST_MORE_EXPORTED"] == "exported"
        assert os.environ["JH_TEST_MORE_DOUBLE"] == "quoted value # kept"
        assert os.environ["JH_TEST_MORE_SINGLE"] == "single # kept"
        assert os.environ["JH_TEST_MORE_INLINE"] == "value"
        assert os.environ["JH_TEST_MORE_HASHNOSPACE"] == "value#kept"
        assert os.environ["JH_TEST_MORE_SPACED"] == "spaced value"
        # Mismatched quotes are not a paired quote, so nothing is stripped.
        assert os.environ["JH_TEST_MORE_MISMATCH"] == "\"not stripped'"
        assert os.environ["JH_TEST_MORE_EXPORT_QUOTED"] == "exported quoted"
        # Pre-existing environment value wins over the file.
        assert os.environ["JH_TEST_MORE_EXISTING"] == "from_env"
    finally:
        for key in keys:
            os.environ.pop(key, None)


def test_unknown_api_route_returns_json_404(client):
    resp = client.get("/api/does-not-exist")
    assert resp.status_code == 404
    assert resp.headers["content-type"].startswith("application/json")
    assert "detail" in resp.json()


def test_serialize_job_row_tolerates_bad_json_columns():
    import server

    row = {
        "id": "x:1",
        "platform": "test",
        "apply_url": "https://example.com/j/1",
        "source_url": "https://example.com/j/1",
        "title": "Engineer",
        "hr_emails": "{not json",
        "skills_json": "also not json",
        "description": "desc",
        "is_saved": 0,
    }
    item = server._serialize_job_row(row)
    assert item["hr_emails"] == []
    assert item["skills"] == []


def test_maybe_enrich_survives_db_write_failure(monkeypatch):
    import asyncio

    import server

    enriched = {
        "title": "Enriched Title",
        "company": "Acme",
        "location": "Remote",
        "work_mode": "Remote",
        "job_type": "",
        "department": "Eng",
        "salary": "",
        "experience": "3-5 years",
        "hr_emails": ["hr@acme.com"],
        "skills": ["Python"],
        "description": "Full enriched description",
        "content_hash": "abc",
    }

    async def fake_enrich(client, row):
        return enriched

    def failing_conn():
        raise RuntimeError("database is locked")

    monkeypatch.setattr(server, "enrich_job_detail", fake_enrich)
    monkeypatch.setattr(server, "get_conn", failing_conn)
    row = {
        "id": "x:1",
        "title": "Old",
        "description": "",
        "apply_url": "https://example.com/jobs/1",
        "is_saved": 0,
    }
    result = asyncio.run(server._maybe_enrich_job("x:1", row))
    assert result["title"] == "Enriched Title"
    assert result["description"] == "Full enriched description"
    item = server._serialize_job_row({**row, **result, "platform": "test", "source_url": row["apply_url"]})
    assert item["skills"] == ["Python"]
    assert item["hr_emails"] == ["hr@acme.com"]
