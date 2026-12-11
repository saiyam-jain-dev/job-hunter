"""FastAPI endpoint tests against an isolated temporary database."""

import json

import db
from tests.helpers import insert_source, make_job


def _add_job(**overrides):
    job_id = overrides.pop("id")
    conn = db.get_conn()
    try:
        source_id = insert_source(conn, platform=overrides.get("platform", "test"), slug=job_id.replace(":", "-"))
        db.bulk_upsert_jobs(conn, source_id, [make_job(job_id, **overrides)])
        conn.commit()
    finally:
        conn.close()


def test_cors_origins_parsing(monkeypatch):
    import server

    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    assert server._cors_origins() == []

    monkeypatch.setenv("CORS_ORIGINS", "https://app.vercel.app, https://admin.example.com ,")
    assert server._cors_origins() == ["https://app.vercel.app", "https://admin.example.com"]


def test_docs_hidden_when_jh_disable_docs(client, monkeypatch):
    monkeypatch.setenv("JH_DISABLE_DOCS", "true")
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404
    assert client.get("/api/health").status_code == 200

    monkeypatch.delenv("JH_DISABLE_DOCS")
    assert client.get("/openapi.json").status_code == 200


def test_stats_on_empty_database(client):
    response = client.get("/api/stats")
    assert response.status_code == 200
    data = response.json()
    assert data["total_jobs"] == 0
    assert data["total_sources"] == len(db.BULK_PORTAL_SOURCES)
    assert data["platforms"] == []


def test_stats_globals_cached_until_disabled(client, monkeypatch):
    assert client.get("/api/stats").json()["total_jobs"] == 0
    _add_job(id="test:stats-cache")
    # Global aggregates are cached (default 30s): still the old count.
    assert client.get("/api/stats").json()["total_jobs"] == 0
    monkeypatch.setenv("JH_STATS_CACHE_SECONDS", "0")
    assert client.get("/api/stats").json()["total_jobs"] == 1


def test_manual_job_roundtrip_and_search(client):
    # Manual job creation is an authenticated, account-scoped action.
    assert client.post("/api/auth/signup", json={"email": "manual@acme.com", "password": "supersafe123", "name": "Manual"}).status_code == 200
    payload = {
        "title": "Backend Engineer",
        "company": "Acme",
        "apply_url": "https://acme.example.com/jobs/1",
        "location": "Remote",
        "description": "We need Python and Django experience.",
    }
    response = client.post("/api/jobs/manual", json=payload)
    assert response.status_code == 200
    job_id = response.json()["id"]
    assert job_id.startswith("manual:")

    detail = client.get(f"/api/jobs/{job_id}")
    assert detail.status_code == 200
    assert detail.json()["job"]["title"] == "Backend Engineer"

    search = client.get("/api/jobs", params={"q": "Python"}).json()
    assert search["total"] == 1
    assert search["items"][0]["id"] == job_id
    assert "Python" in search["items"][0]["skills"]


def test_saved_job_toggle(client):
    _signup(client)
    _add_job(id="test:1:saved")
    assert client.put("/api/jobs/test:1:saved/saved", json={"saved": True}).json() == {
        "id": "test:1:saved",
        "is_saved": True,
    }
    assert client.get("/api/jobs", params={"saved_only": True}).json()["total"] == 1
    assert client.put("/api/jobs/test:1:saved/saved", json={"saved": False}).json()["is_saved"] is False
    assert client.get("/api/jobs", params={"saved_only": True}).json()["total"] == 0


def test_remote_mode_and_work_mode_filters(client):
    _add_job(id="test:1:remote", work_mode="Remote")
    _add_job(id="test:1:hybrid", work_mode="Hybrid")

    remote = client.get("/api/jobs", params={"remote_mode": "remote"}).json()
    assert [item["id"] for item in remote["items"]] == ["test:1:remote"]

    hybrid = client.get("/api/jobs", params={"remote_mode": "hybrid"}).json()
    assert [item["id"] for item in hybrid["items"]] == ["test:1:hybrid"]

    onsite = client.get("/api/jobs", params={"remote_mode": "on-site"}).json()
    assert onsite["total"] == 0

    # Explicit work_mode wins when both filters are supplied.
    combined = client.get("/api/jobs", params={"work_mode": "Remote", "remote_mode": "hybrid"}).json()
    assert [item["id"] for item in combined["items"]] == ["test:1:remote"]


def test_salary_like_filter_escapes_wildcards(client):
    _add_job(id="test:1:percent", salary="$100k (50% bonus)")
    _add_job(id="test:1:plain", salary="$200k")

    percent = client.get("/api/jobs", params={"salary": "%"}).json()
    assert [item["id"] for item in percent["items"]] == ["test:1:percent"]

    plain = client.get("/api/jobs", params={"salary": "200k"}).json()
    assert [item["id"] for item in plain["items"]] == ["test:1:plain"]


def test_resume_upload_and_get(client):
    _signup(client)
    raw_text = """Jane Doe
jane@acme.com
Skills: Python, Django
Experience:
- Built APIs with Python
"""
    response = client.post("/api/resume", data={"text": raw_text, "provider": "local"})
    assert response.status_code == 200
    body = response.json()
    assert body["provider_used"] == "local-heuristic"
    assert body["parsed"]["name"] == "Jane Doe"

    latest = client.get("/api/resume").json()["resume"]
    assert latest["id"] == body["id"]
    assert latest["parsed"]["email"] == "jane@acme.com"


def test_resume_save_normalizes_and_invalidates_tailored_cache(client):
    _signup(client)
    raw_text = """Jane Doe
jane@acme.com
Skills: Python, Django
Experience:
- Built APIs with Python
"""
    resume_id = client.post("/api/resume", data={"text": raw_text, "provider": "local"}).json()["id"]
    _add_job(id="test:1:tailor")

    first = client.post(
        f"/api/jobs/test:1:tailor/tailor",
        json={"provider": "local", "fresh": False, "resume_id": resume_id},
    )
    assert first.status_code == 200
    assert first.json()["cached"] is False
    assert first.json()["provider_used"] == "local-keyword-fallback"

    cached = client.post(
        f"/api/jobs/test:1:tailor/tailor",
        json={"provider": "local", "fresh": False, "resume_id": resume_id},
    )
    assert cached.status_code == 200
    assert cached.json()["cached"] is True
    assert client.get("/api/jobs/test:1:tailor").json()["tailored"] is not None

    edited = {
        "name": "  Jane Doe ",
        "skills": ["Python", "  ", ""],
        "experience": [{"title": " Dev ", "bullets": ["Built APIs", "", "   "]}],
    }
    saved = client.put("/api/resume", params={"resume_id": resume_id}, json=edited)
    assert saved.status_code == 200
    parsed = saved.json()["parsed"]
    assert parsed["name"] == "Jane Doe"
    assert parsed["skills"] == ["Python"]
    assert parsed["experience"][0]["title"] == "Dev"
    assert parsed["experience"][0]["bullets"] == ["Built APIs"]

    # The cached tailored CV was built from the previous base resume and must be gone.
    assert client.get("/api/jobs/test:1:tailor").json()["tailored"] is None
    conn = db.get_conn()
    try:
        assert conn.execute("SELECT COUNT(*) FROM tailored_cvs WHERE resume_id = ?", (resume_id,)).fetchone()[0] == 0
    finally:
        conn.close()


def test_save_tailored_cv_normalizes_bullets(client):
    _signup(client)
    raw_text = """Jane Doe
jane@acme.com
Skills: Python
Experience:
- Built APIs with Python
"""
    resume_id = client.post("/api/resume", data={"text": raw_text, "provider": "local"}).json()["id"]
    _add_job(id="test:1:save")
    client.post(
        "/api/jobs/test:1:save/tailor",
        json={"provider": "local", "fresh": False, "resume_id": resume_id},
    )

    payload = {
        "resume_id": resume_id,
        "tailored_cv": {
            "name": " Jane Doe ",
            "skills": ["Python", ""],
            "experience": [{"title": "Dev", "bullets": ["Kept", "", "  "]}],
        },
        "cover_letter": "Hello",
    }
    assert client.put("/api/jobs/test:1:save/tailor", json=payload).status_code == 200

    tailored = client.get("/api/jobs/test:1:save").json()["tailored"]
    assert tailored["tailored_cv"]["name"] == "Jane Doe"
    assert tailored["tailored_cv"]["skills"] == ["Python"]
    assert tailored["tailored_cv"]["experience"][0]["bullets"] == ["Kept"]
    assert tailored["cover_letter"] == "Hello"


def test_smart_search_returns_plan_without_crashing(client):
    _add_job(id="test:1:smart", title="Python Developer", work_mode="Remote", description="Python services")

    response = client.post(
        "/api/jobs/smart-search",
        json={"query": "python remote", "provider": "local"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["plan"]["provider_used"] == "local-fallback"
    assert data["plan"]["work_mode"] == "Remote"
    assert data["plan"]["keywords"] == ["python"]
    assert data["total"] == 1
    assert data["items"][0]["id"] == "test:1:smart"


def test_save_resume_without_resume_returns_404(client):
    _signup(client)
    assert client.put("/api/resume", json={"name": "Nobody"}).status_code == 404


# ── Accounts and per-user scoping ────────────────────────────────────────────


def _signup(client, email="user@acme.com", password="supersecret"):
    response = client.post(
        "/api/auth/signup", json={"email": email, "password": password, "name": "User"}
    )
    assert response.status_code == 200, response.text
    return response.json()["user"]


def test_auth_signup_login_logout_me(client):
    assert client.get("/api/auth/me").json()["user"] is None

    user = _signup(client)
    assert user["email"] == "user@acme.com"
    assert "password_hash" not in user
    assert client.get("/api/auth/me").json()["user"]["id"] == user["id"]

    # Duplicate signup is rejected.
    duplicate = client.post(
        "/api/auth/signup", json={"email": "user@acme.com", "password": "supersecret"}
    )
    assert duplicate.status_code == 400

    assert client.post("/api/auth/logout").json() == {"ok": True}
    assert client.get("/api/auth/me").json()["user"] is None

    assert client.post(
        "/api/auth/login", json={"email": "user@acme.com", "password": "wrongpass"}
    ).status_code == 401
    assert client.post(
        "/api/auth/login", json={"email": "user@acme.com", "password": "supersecret"}
    ).status_code == 200
    assert client.get("/api/auth/me").json()["user"]["id"] == user["id"]


def test_saved_jobs_are_scoped_per_account(client):
    _add_job(id="test:1:scoped")

    # Anonymous visitors cannot save jobs or view saved jobs (even with legacy rows).
    conn = db.get_conn()
    try:
        conn.execute("INSERT OR IGNORE INTO saved_jobs (job_id) VALUES (?)", ("test:1:scoped",))
        conn.commit()
    finally:
        conn.close()
    assert client.put("/api/jobs/test:1:scoped/saved", json={"saved": True}).status_code == 401
    assert client.get("/api/jobs", params={"saved_only": True}).json()["total"] == 0

    _signup(client, email="user1@acme.com")
    assert client.get("/api/jobs", params={"saved_only": True}).json()["total"] == 0

    assert client.put("/api/jobs/test:1:scoped/saved", json={"saved": True}).status_code == 200
    assert client.get("/api/jobs", params={"saved_only": True}).json()["total"] == 1
    assert client.get("/api/stats").json()["saved_jobs"] == 1

    # A second account has its own empty saved list; anonymous view has 0.
    client.cookies.clear()
    assert client.get("/api/stats").json()["saved_jobs"] == 0
    _signup(client, email="user2@acme.com")
    assert client.get("/api/jobs", params={"saved_only": True}).json()["total"] == 0


def test_resumes_are_scoped_per_account(client):
    raw_text = """Jane Doe
jane@acme.com
Skills: Python, Django
Experience:
- Built APIs with Python
"""
    # Anonymous visitors cannot upload and see no resume.
    assert client.post("/api/resume", data={"text": raw_text, "provider": "local"}).status_code == 401
    assert client.get("/api/resume").json()["resume"] is None

    _signup(client, email="user1@acme.com")
    assert client.get("/api/resume").json()["resume"] is None

    user1_resume = client.post("/api/resume", data={"text": raw_text, "provider": "local"}).json()
    assert client.get("/api/resume").json()["resume"]["id"] == user1_resume["id"]

    # Second account does not see the first user's resume, nor does an anonymous visitor.
    client.cookies.clear()
    assert client.get("/api/resume").json()["resume"] is None
    _signup(client, email="user2@acme.com")
    assert client.get("/api/resume").json()["resume"] is None


def test_saved_search_notifications_and_applications_require_auth(client):
    for path, method in (
        ("/api/saved-searches", "get"),
        ("/api/notifications", "get"),
        ("/api/applications", "get"),
    ):
        assert getattr(client, method)(path).status_code == 401

    _signup(client)
    _add_job(id="test:1:notify", title="Python Developer", description="Python services")
    conn = db.get_conn()
    try:
        conn.execute("UPDATE jobs SET fetched_at = '2999-01-01T00:00:00Z' WHERE id = 'test:1:notify'")
        conn.commit()
    finally:
        conn.close()

    created = client.post(
        "/api/saved-searches",
        json={"name": "Python roles", "query": "Python", "work_mode": "Remote"},
    )
    assert created.status_code == 200
    search = created.json()["item"]

    listing = client.get("/api/notifications").json()
    assert listing["unread"] == 1
    assert "Python roles" in listing["items"][0]["title"]

    marked = client.post("/api/notifications/read", json={})
    assert marked.json()["marked"] == 1
    assert client.get("/api/notifications").json()["unread"] == 0

    assert client.delete(f"/api/saved-searches/{search['id']}").json() == {"ok": True}
    assert client.get("/api/saved-searches").json()["items"] == []


def test_application_tracking_and_apply_endpoint(client):
    _signup(client)
    _add_job(id="test:1:apply")

    created = client.post(
        "/api/applications", json={"job_id": "test:1:apply", "status": "prepared", "notes": "Draft"}
    )
    assert created.status_code == 200
    app = created.json()["item"]
    assert app["status"] == "prepared"

    applied = client.post("/api/jobs/test:1:apply/apply", json={})
    assert applied.status_code == 200
    body = applied.json()
    assert body["application"]["status"] == "applied"
    assert body["application"]["applied_at"] is not None
    assert body["apply_url"] == "https://acme.example.com/apply"

    listed = client.get("/api/applications").json()["items"]
    assert len(listed) == 1
    assert listed[0]["title"] == "Software Engineer"

    assert client.delete(f"/api/applications/{app['id']}").json() == {"ok": True}
    assert client.get("/api/applications").json()["items"] == []


def test_application_status_must_reference_existing_job(client):
    _signup(client)
    response = client.post("/api/applications", json={"job_id": "missing:job", "status": "applied"})
    assert response.status_code == 404


def test_mutating_endpoints_require_auth(client):
    # Without a session, state-changing endpoints must reject with 401.
    assert client.post("/api/settings/keys", json={"groq_api_key": "x"}).status_code == 401
    assert client.post("/api/sync", json={}).status_code == 401
    assert client.post("/api/sources", json={"url": "https://example.invalid"}).status_code == 401
    assert client.post("/api/jobs/manual", json={"title": "T", "description": "d"}).status_code == 401

    # With a session they are allowed through (input validation still applies).
    _signup(client)
    assert client.post("/api/settings/keys", json={"groq_api_key": "x"}).status_code == 200
    assert client.post("/api/sync", json={}).status_code == 200
    assert client.post("/api/sources", json={"url": "https://example.invalid"}).status_code != 401
    assert client.post("/api/jobs/manual", json={"title": "T", "description": "d"}).status_code == 200


def test_apply_does_not_leak_other_users_tailored_cv(client):
    from fastapi.testclient import TestClient

    import server

    # User A: uploads a resume and tailors the job (drafts a cover letter).
    _signup(client, email="alice@acme.com", password="supersafe123")
    raw = "Alice Smith\nalice@acme.com\nSkills: Python\nExperience: - Built APIs with Python\n"
    assert client.post("/api/resume", data={"text": raw, "provider": "local"}).status_code == 200
    _add_job(id="test:1:idort", title="Python Engineer", description="We need Python.")
    assert client.post("/api/jobs/test:1:idort/tailor", json={"provider": "local", "fresh": False}).status_code == 200
    alice_detail = client.get("/api/jobs/test:1:idort").json()
    assert alice_detail.get("tailored")
    assert alice_detail["tailored"]["cover_letter"]

    # User B: a separate session applies to the same job. User B must not
    # receive User A's cover letter / email draft (IDOR).
    client_b = TestClient(server.app)
    assert client_b.post("/api/auth/signup", json={"email": "bob@acme.com", "password": "supersafe123"}).status_code == 200
    b_apply = client_b.post("/api/jobs/test:1:idort/apply", json={})
    assert b_apply.status_code == 200, b_apply.text
    assert b_apply.json()["cover_letter"] == ""
    assert b_apply.json()["hr_email_subject"] == ""
    assert b_apply.json()["hr_email_body"] == ""

    # User B's own applications list is empty of Alice's data.
    b_apps = client_b.get("/api/applications").json()["items"]
    assert len(b_apps) == 1
    assert b_apps[0]["status"] == "applied"


def test_accurate_role_location_experience_filters(client):
    today = db.utc_iso()
    _add_job(
        id="test:filter:jr-java",
        title="Junior Java Developer",
        location="Bengaluru, Karnataka, India",
        work_mode="Hybrid",
        experience="0-2 years",
        posted_at=today,
    )
    _add_job(
        id="test:filter:sr-js",
        title="Senior JavaScript Frontend Engineer",
        location="US,CA,San Francisco",
        work_mode="On-site",
        experience="6+ years",
        posted_at=today,
    )
    _add_job(
        id="test:filter:mid-py",
        title="Backend Python Engineer",
        location="IN,Hyderabad-Sattva",
        work_mode="Remote",
        experience="3-5 years",
        posted_at=today,
    )
    _add_job(
        id="test:filter:intern",
        title="Software Engineering Intern",
        location="Berlin, Germany",
        work_mode="Hybrid",
        experience="18 years",  # false age string should not match senior/mid
        posted_at=today,
    )

    # Role filter: "Java Developer" matches Java, NOT JavaScript
    r_java = client.get("/api/jobs", params={"role": "Java Developer"}).json()
    assert [j["id"] for j in r_java["items"]] == ["test:filter:jr-java"]

    r_backend = client.get("/api/jobs", params={"role": "backend"}).json()
    assert {j["id"] for j in r_backend["items"]} == {"test:filter:jr-java", "test:filter:mid-py"}

    # Location filter: India matches both Bengaluru and IN,Hyderabad-Sattva
    r_india = client.get("/api/jobs", params={"location": "India"}).json()
    assert {j["id"] for j in r_india["items"]} == {"test:filter:jr-java", "test:filter:mid-py"}

    r_usa = client.get("/api/jobs", params={"location": "USA"}).json()
    assert [j["id"] for j in r_usa["items"]] == ["test:filter:sr-js"]

    # Experience filter: accurate tiers without age-string false positives
    r_entry = client.get("/api/jobs", params={"experience": "entry"}).json()
    assert [j["id"] for j in r_entry["items"]] == ["test:filter:jr-java"]

    r_mid = client.get("/api/jobs", params={"experience": "mid"}).json()
    assert [j["id"] for j in r_mid["items"]] == ["test:filter:mid-py"]

    r_senior = client.get("/api/jobs", params={"experience": "senior"}).json()
    assert [j["id"] for j in r_senior["items"]] == ["test:filter:sr-js"]

    r_intern = client.get("/api/jobs", params={"experience": "internship"}).json()
    assert [j["id"] for j in r_intern["items"]] == ["test:filter:intern"]
