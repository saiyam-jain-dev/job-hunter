"""Regression tests for bugs found in the deep-review pass."""

import db
from tests.helpers import insert_source, make_job


def _signup(client, email="first@acme.com"):
    resp = client.post(
        "/api/auth/signup",
        json={"email": email, "password": "supersafe123", "name": "First"},
    )
    assert resp.status_code == 200
    return resp.json()["user"]


def _add_job(**overrides):
    job_id = overrides.pop("id")
    conn = db.get_conn()
    try:
        source_id = insert_source(
            conn, platform=overrides.get("platform", "test"), slug=job_id.replace(":", "-")
        )
        db.bulk_upsert_jobs(conn, source_id, [make_job(job_id, **overrides)])
        conn.commit()
    finally:
        conn.close()


# ── Connectors / extractors ──────────────────────────────────────────────────


def test_to_iso_ts_parses_string_epochs():
    from connectors import _to_iso_ts

    assert _to_iso_ts("1700000000") == "2023-11-14T22:13:20Z"
    assert _to_iso_ts("1700000000000") == "2023-11-14T22:13:20Z"
    assert _to_iso_ts(1700000000) == "2023-11-14T22:13:20Z"
    assert _to_iso_ts("2024-01-02") == "2024-01-02T00:00:00Z"


def test_is_web_url_blocks_private_and_loopback_targets():
    from connectors import is_web_url

    for url in (
        "http://169.254.169.254/latest/meta-data/",
        "http://127.0.0.1:8000/admin",
        "http://[::1]/x",
        "http://0.0.0.0/x",
        "http://10.0.0.5/x",
        "http://172.16.0.5/x",
        "http://192.168.1.1/x",
        "http://localhost:8000/x",
        "http://metadata/x",
        "http://2130706433/x",  # decimal 127.0.0.1
        "http://127.1/x",  # inet_aton shorthand
    ):
        assert is_web_url(url) is False, url
    assert is_web_url("https://boards.greenhouse.io/acme") is True
    assert is_web_url("https://8.8.8.8/jobs") is True


def test_detect_source_rejects_metadata_ip():
    from connectors import detect_source_from_url

    for url in ("http://169.254.169.254/latest", "http://127.0.0.1/admin"):
        try:
            detect_source_from_url(url)
            raised = False
        except ValueError:
            raised = True
        assert raised, url


def test_parse_experience_years_months_is_not_a_range():
    from extractors import parse_experience_years

    assert parse_experience_years("2 years 6 months") == (2, 3)
    assert parse_experience_years("3-5 years") == (3, 5)
    assert parse_experience_years("5+ years") == (5, 20)


def test_strip_html_drops_unclosed_script():
    from extractors import strip_html

    out = strip_html("<p>Hello role</p><script>var secret = 1")
    assert out == "Hello role"


# ── DB: fetched_at churn + FTS reactivation ──────────────────────────────────


def test_bulk_upsert_identical_job_is_a_true_noop(isolated_db):
    conn = db.get_conn()
    try:
        source_id = insert_source(conn)
        job = make_job("test:1:noop")
        db.bulk_upsert_jobs(conn, source_id, [job])
        conn.commit()
        conn.execute(
            "UPDATE jobs SET fetched_at = '2000-01-01T00:00:00Z' WHERE id = ?", (job["id"],)
        )
        conn.commit()
        total, changed = db.bulk_upsert_jobs(conn, source_id, [job])
        conn.commit()
        assert (total, changed) == (1, 0)
        assert (
            conn.execute("SELECT fetched_at FROM jobs WHERE id = ?", (job["id"],)).fetchone()[0]
            == "2000-01-01T00:00:00Z"
        )
    finally:
        conn.close()


def test_reactivated_job_regains_fts_row(isolated_db):
    conn = db.get_conn()
    try:
        source_id = insert_source(conn)
        job = make_job("test:1:reactivate")
        db.bulk_upsert_jobs(conn, source_id, [job])
        conn.commit()
        # Simulate cleanup_stale_jobs: deactivate + delete FTS.
        conn.execute("UPDATE jobs SET is_active = 0 WHERE id = ?", (job["id"],))
        conn.execute("DELETE FROM jobs_fts WHERE job_id = ?", (job["id"],))
        conn.commit()
        total, changed = db.bulk_upsert_jobs(conn, source_id, [job])
        conn.commit()
        assert (total, changed) == (1, 1)
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM jobs_fts WHERE job_id = ?", (job["id"],)
            ).fetchone()[0]
            == 1
        )
        assert (
            conn.execute(
                "SELECT job_id FROM jobs_fts WHERE jobs_fts MATCH ?", ('"python"*',)
            ).fetchone()[0]
            == job["id"]
        )
    finally:
        conn.close()


def test_close_missing_jobs_removes_fts_rows(isolated_db):
    conn = db.get_conn()
    try:
        source_id = insert_source(conn)
        db.bulk_upsert_jobs(
            conn, source_id, [make_job("test:1:keep"), make_job("test:1:drop")]
        )
        conn.commit()
        closed = db.close_missing_jobs(conn, source_id, {"test:1:keep"})
        conn.commit()
        assert closed == 1
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM jobs_fts WHERE job_id = 'test:1:drop'"
            ).fetchone()[0]
            == 0
        )
    finally:
        conn.close()


# ── Auth / admin gating ──────────────────────────────────────────────────────


def test_first_user_is_admin_second_user_is_not(client):
    from fastapi.testclient import TestClient

    import server

    first = _signup(client)
    assert first["is_admin"] is True
    # Admin (first user) can rotate the global LLM keys.
    assert client.post("/api/settings/keys", json={"groq_api_key": "x"}).status_code == 200

    other = TestClient(server.app)
    second = other.post(
        "/api/auth/signup",
        json={"email": "second@acme.com", "password": "supersafe123", "name": "Second"},
    ).json()["user"]
    assert second["is_admin"] is False
    # A regular tenant must not overwrite global keys or run destructive cleanup.
    assert other.post("/api/settings/keys", json={"groq_api_key": "y"}).status_code == 403
    assert other.post("/api/admin/cleanup-stale-jobs").status_code == 403
    assert client.post("/api/admin/cleanup-stale-jobs").status_code == 200


def test_single_source_sync_requires_auth(client):
    assert client.post("/api/sources/1/sync").status_code == 401


def test_health_endpoint(client):
    assert client.get("/api/health").json() == {"status": "ok"}


def test_jwt_secret_read_from_env_after_import(monkeypatch):
    import auth_jwt
    from jose import jwt as jose_jwt

    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-for-regression")
    monkeypatch.setenv("JWT_ACCESS_TOKEN_MINUTES", "not-a-number")
    token = auth_jwt.create_access_token(7, "user@acme.com")
    payload = jose_jwt.decode(token, "test-secret-for-regression", algorithms=["HS256"])
    assert payload["sub"] == "7"
    assert auth_jwt.decode_token(token)["sub"] == "7"
    assert auth_jwt._access_token_minutes() == 15


def test_logout_revokes_access_token(client):
    _signup(client)
    token = client.cookies.get("access_token")
    assert token
    assert client.get("/api/auth/me").json()["user"] is not None
    assert client.post("/api/auth/logout").status_code == 200
    # Replay the pre-logout access token: it must no longer authenticate.
    client.cookies.set("access_token", token)
    assert client.get("/api/auth/me").json()["user"] is None


# ── Server behaviour ─────────────────────────────────────────────────────────


def test_saved_jobs_survive_freshness_window(client):
    _signup(client)
    _add_job(id="test:1:old", posted_at="2020-01-01T00:00:00Z")
    assert client.get("/api/jobs").json()["total"] == 0
    assert (
        client.put("/api/jobs/test:1:old/saved", json={"saved": True}).json()["is_saved"]
        is True
    )
    saved = client.get("/api/jobs", params={"saved_only": True}).json()
    assert [item["id"] for item in saved["items"]] == ["test:1:old"]


def test_role_filter_matches_department(client):
    _add_job(id="test:1:dept-backend", title="Engineer", department="Backend")
    result = client.get("/api/jobs", params={"role": "backend"}).json()
    assert [item["id"] for item in result["items"]] == ["test:1:dept-backend"]


def test_resume_upload_size_limit(client, monkeypatch):
    import server

    _signup(client)
    monkeypatch.setattr(server, "MAX_RESUME_BYTES", 1024)
    resp = client.post(
        "/api/resume",
        files={"file": ("resume.txt", b"x" * 4096)},
        data={"provider": "local"},
    )
    assert resp.status_code == 413
