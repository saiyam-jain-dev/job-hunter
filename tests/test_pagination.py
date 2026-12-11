"""Pagination tests for /api/jobs and /api/sources, plus direct tests of
``server.cleanup_stale_jobs`` against an isolated database.

The ``_add_job`` helper duplicates the pattern in tests/test_server.py
(local copy so this file does not depend on that module's internals).
"""

import db
from server import cleanup_stale_jobs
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


def _add_job_to_source(conn, source_id, job_id, **overrides):
    db.bulk_upsert_jobs(conn, source_id, [make_job(job_id, **overrides)])


# ── /api/jobs pagination ─────────────────────────────────────────────────────


def test_jobs_pagination_pages_and_totals(client):
    for number in range(1, 6):
        _add_job(id=f"test:page:{number}")

    first_page = client.get("/api/jobs", params={"limit": 2, "offset": 0})
    assert first_page.status_code == 200, first_page.text
    first = first_page.json()
    assert first["total"] == 5
    assert len(first["items"]) == 2
    first_ids = {item["id"] for item in first["items"]}

    last = client.get("/api/jobs", params={"limit": 2, "offset": 4}).json()
    assert last["total"] == 5
    assert len(last["items"]) == 1
    assert {item["id"] for item in last["items"]}.isdisjoint(first_ids)

    beyond = client.get("/api/jobs", params={"limit": 2, "offset": 99}).json()
    assert beyond["total"] == 5
    assert beyond["items"] == []


def test_jobs_pagination_rejects_out_of_range_params(client):
    assert client.get("/api/jobs", params={"limit": 0}).status_code == 422
    assert client.get("/api/jobs", params={"limit": 201}).status_code == 422
    assert client.get("/api/jobs", params={"offset": -1}).status_code == 422


# ── /api/sources pagination ──────────────────────────────────────────────────


def test_sources_pagination_pages_and_totals(client):
    first_response = client.get("/api/sources", params={"limit": 1, "offset": 0})
    assert first_response.status_code == 200, first_response.text
    first = first_response.json()
    total = first["total"]
    assert total >= len(db.BULK_PORTAL_SOURCES)
    assert len(first["items"]) == 1

    second = client.get("/api/sources", params={"limit": 1, "offset": 1}).json()
    assert second["total"] == total
    assert len(second["items"]) == 1
    assert second["items"][0]["id"] != first["items"][0]["id"]

    beyond = client.get(
        "/api/sources", params={"limit": 1, "offset": total + 100}
    ).json()
    assert beyond["total"] == total
    assert beyond["items"] == []


# ── cleanup_stale_jobs ───────────────────────────────────────────────────────


def test_cleanup_stale_jobs_deactivates_old_and_disables_only_affected_source(client):
    old_posted_at = "2020-01-01T00:00:00Z"
    conn = db.get_conn()
    try:
        source_a = insert_source(
            conn, platform="greenhouse", slug="stale-a", name="Stale A"
        )
        source_b = insert_source(
            conn, platform="greenhouse", slug="fresh-b", name="Fresh B"
        )
        manual_source = insert_source(
            conn, platform="manual", slug="manual", name="Manually Added Jobs"
        )
        # Source A: single old job. Source B: single fresh job (make_job's
        # default posted_at is recent). Manual: single old job.
        _add_job_to_source(
            conn, source_a, "test:stale:a",
            platform="greenhouse", posted_at=old_posted_at,
        )
        _add_job_to_source(
            conn, source_b, "test:fresh:b", platform="greenhouse",
        )
        _add_job_to_source(
            conn, manual_source, "manual:stale:1",
            platform="manual", posted_at=old_posted_at,
        )
        # Isolate from the fixture-seeded bulk portals: they are enabled
        # with no jobs in this database and are not under test here, so
        # cleanup's source sweep would otherwise count them as disabled
        # alongside source A. Disable everything except A/B/manual first.
        conn.execute(
            "UPDATE sources SET enabled = 0 WHERE id NOT IN (?, ?, ?)",
            (source_a, source_b, manual_source),
        )
        conn.commit()
    finally:
        conn.close()

    result = cleanup_stale_jobs(max_age_days=30)

    assert result["deactivated_jobs"] == 2
    assert result["disabled_sources"] == 1

    conn = db.get_conn()
    try:
        def job_row(job_id):
            return conn.execute(
                "SELECT is_active FROM jobs WHERE id = ?", (job_id,)
            ).fetchone()

        def fts_count(job_id):
            return conn.execute(
                "SELECT COUNT(*) FROM jobs_fts WHERE job_id = ?", (job_id,)
            ).fetchone()[0]

        def source_enabled(source_id):
            return conn.execute(
                "SELECT enabled FROM sources WHERE id = ?", (source_id,)
            ).fetchone()[0]

        # Old jobs deactivated and their FTS rows removed.
        assert job_row("test:stale:a")["is_active"] == 0
        assert job_row("manual:stale:1")["is_active"] == 0
        assert fts_count("test:stale:a") == 0
        assert fts_count("manual:stale:1") == 0

        # Fresh job untouched and still active.
        assert job_row("test:fresh:b")["is_active"] == 1

        # Only source A is disabled: B still has a fresh job and the manual
        # source is exempt from disabling.
        assert source_enabled(source_a) == 0
        assert source_enabled(source_b) == 1
        assert source_enabled(manual_source) == 1
    finally:
        conn.close()

    # Idempotent: a second run deactivates nothing more.
    second = cleanup_stale_jobs(max_age_days=30)
    assert second["deactivated_jobs"] == 0

    conn = db.get_conn()
    try:
        assert conn.execute(
            "SELECT is_active FROM jobs WHERE id = 'test:fresh:b'"
        ).fetchone()["is_active"] == 1
    finally:
        conn.close()
