"""Database tests. Every test runs against a throwaway database via isolated_db."""

import pytest

import db
from tests.helpers import insert_source, make_job


def test_get_conn_opens_isolated_wal_database(isolated_db, tmp_path):
    conn = db.get_conn()
    try:
        journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        database_file = conn.execute("PRAGMA database_list").fetchone()[2]
    finally:
        conn.close()
    assert journal_mode.lower() == "wal"
    assert str(tmp_path / "data" / "jobhunter.db") == database_file


def test_init_db_creates_expected_schema(isolated_db):
    conn = db.get_conn()
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()
    expected = {"sources", "jobs", "jobs_fts", "saved_jobs", "resumes", "tailored_cvs", "sync_runs"}
    assert expected <= tables


def test_seed_sources_only_inserts_bulk_portals(isolated_db):
    conn = db.get_conn()
    try:
        platforms = [row[0] for row in conn.execute("SELECT platform FROM sources")]
    finally:
        conn.close()
    assert sorted(platforms) == sorted(portal[0] for portal in db.BULK_PORTAL_SOURCES)


def test_bulk_upsert_jobs_is_idempotent_and_reindexes(isolated_db):
    conn = db.get_conn()
    try:
        source_id = insert_source(conn)
        job = make_job("test:1:abc")
        total, changed = db.bulk_upsert_jobs(conn, source_id, [job])
        assert (total, changed) == (1, 1)

        stored = conn.execute(
            "SELECT title, work_mode, skills_json, has_hr_email FROM jobs WHERE id = ?", (job["id"],)
        ).fetchone()
        assert stored["title"] == "Software Engineer"
        assert stored["work_mode"] == "Remote"
        assert stored["skills_json"] == '["Python"]'
        assert stored["has_hr_email"] == 1
        assert conn.execute("SELECT COUNT(*) FROM jobs_fts WHERE job_id = ?", (job["id"],)).fetchone()[0] == 1

        total2, changed2 = db.bulk_upsert_jobs(conn, source_id, [job])
        assert (total2, changed2) == (1, 0)

        updated = dict(job, title="Staff Engineer", content_hash="hash-changed")
        total3, changed3 = db.bulk_upsert_jobs(conn, source_id, [updated])
        assert (total3, changed3) == (1, 1)
        assert conn.execute("SELECT title FROM jobs WHERE id = ?", (job["id"],)).fetchone()[0] == "Staff Engineer"
    finally:
        conn.close()


def test_close_missing_jobs_closes_only_absent_rows(isolated_db):
    conn = db.get_conn()
    try:
        source_id = insert_source(conn)
        db.bulk_upsert_jobs(conn, source_id, [make_job("test:1:keep"), make_job("test:1:drop")])
        closed = db.close_missing_jobs(conn, source_id, {"test:1:keep"})
        assert closed == 1
        rows = dict(
            conn.execute("SELECT id, is_active FROM jobs WHERE source_id = ?", (source_id,)).fetchall()
        )
        assert rows == {"test:1:keep": 1, "test:1:drop": 0}
    finally:
        conn.close()


def test_update_source_after_fetch_status_transitions(isolated_db):
    conn = db.get_conn()
    try:
        source_id = insert_source(conn)

        db.update_source_after_fetch(
            conn, source_id, "ok", job_count=3, etag='W/"abc"', last_modified="Mon, 01 Jan 2024 00:00:00 GMT"
        )
        row = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
        assert row["last_status"] == "ok"
        assert row["job_count"] == 3
        assert row["etag"] == 'W/"abc"'
        assert row["fail_streak"] == 0
        assert row["last_error"] is None
        assert row["next_fetch_at"] is not None

        db.update_source_after_fetch(conn, source_id, "not_modified", job_count=3)
        assert conn.execute("SELECT last_status FROM sources WHERE id = ?", (source_id,)).fetchone()[0] == "ok_304"

        db.update_source_after_fetch(conn, source_id, "error", error="HTTP 500", current_fail_streak=0)
        row = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
        assert (row["last_status"], row["fail_streak"], row["last_error"]) == ("error", 1, "HTTP 500")

        db.update_source_after_fetch(conn, source_id, "error", error="HTTP 500", current_fail_streak=1)
        assert conn.execute("SELECT fail_streak FROM sources WHERE id = ?", (source_id,)).fetchone()[0] == 2

        db.update_source_after_fetch(conn, source_id, "gone")
        row = conn.execute("SELECT enabled, last_status FROM sources WHERE id = ?", (source_id,)).fetchone()
        assert (row["enabled"], row["last_status"]) == (0, "gone")
    finally:
        conn.close()


def test_init_db_enables_pending_sources_for_supported_platforms(isolated_db):
    conn = db.get_conn()
    try:
        pending = insert_source(conn, platform="eightfold", slug="pending-co", enabled=0)
        errored = conn.execute(
            "INSERT INTO sources (platform, slug, name, board_url, priority, enabled, last_status)"
            " VALUES ('jibe', 'errored-co', 'Errored', '', 10, 0, 'error')"
        ).lastrowid
        gone = conn.execute(
            "INSERT INTO sources (platform, slug, name, board_url, priority, enabled, last_status)"
            " VALUES ('icims', 'gone-co', 'Gone', '', 10, 0, 'gone')"
        ).lastrowid
        conn.commit()
    finally:
        conn.close()

    db.init_db()

    conn = db.get_conn()
    try:
        state = dict(conn.execute("SELECT id, enabled FROM sources").fetchall())
    finally:
        conn.close()
    assert state[pending] == 1
    assert state[errored] == 0
    assert state[gone] == 0


def test_format_board_url_covers_new_platforms():
    assert db._format_board_url("eightfold", "acme") == "https://acme.eightfold.ai"
    assert db._format_board_url("jibe", "careers.acme.com") == "https://careers.acme.com"
    assert db._format_board_url("oraclecloud", "acme.fa.us2.oraclecloud.com") == "https://acme.fa.us2.oraclecloud.com"
    assert db._format_board_url("softgarden", "acme.softgarden.io") == "https://acme.softgarden.io"
    assert db._format_board_url("jazzhr", "acme") == "https://acme.applytojob.com/apply/jobs"
    assert db._format_board_url("jobvite", "acme") == "https://jobs.jobvite.com/acme/jobs"
    assert db._format_board_url("jobscore", "acme") == "https://careers.jobscore.com/careers/acme"
    assert db._format_board_url("icims", "acme") == "https://acme.icims.com/jobs/search?ss=1"
    assert db._format_board_url("successfactors", "careers.acme.com") == "https://careers.acme.com/search/?q="
    assert db._format_board_url("ukg", "recruiting.ultipro.com:ACM:abc") == "https://recruiting.ultipro.com/ACM/JobBoard/abc"


def test_get_due_sources_skips_future_and_disabled_rows(isolated_db):
    conn = db.get_conn()
    try:
        due = insert_source(conn, platform="himalayas", slug="due", priority=90)
        future = insert_source(conn, platform="himalayas", slug="future", priority=90)
        disabled = insert_source(conn, platform="himalayas", slug="disabled", priority=90, enabled=0)
        conn.execute("UPDATE sources SET next_fetch_at = '2000-01-01T00:00:00Z' WHERE id = ?", (due,))
        conn.execute("UPDATE sources SET next_fetch_at = '2999-01-01T00:00:00Z' WHERE id = ?", (future,))
        conn.commit()
        due_ids = [row["id"] for row in db.get_due_sources(conn, limit=25, include_bulk=True)]
        assert due in due_ids
        assert future not in due_ids
        assert disabled not in due_ids
    finally:
        conn.close()


def test_bulk_upsert_preserves_enriched_details_on_list_only_resync(isolated_db):
    conn = db.get_conn()
    try:
        sid = insert_source(conn, platform="smartrecruiters", slug="acme")
        # Initial list-only sync inserts empty description & location.
        db.bulk_upsert_jobs(
            conn,
            sid,
            [
                {
                    "id": "smartrecruiters:acme:1",
                    "platform": "smartrecruiters",
                    "company": "Acme",
                    "title": "Python Engineer",
                    "location": "",
                    "work_mode": "Unspecified",
                    "apply_url": "https://jobs.smartrecruiters.com/acme/1",
                    "description": "",
                    "content_hash": "hash-empty",
                }
            ],
        )
        # Detail enrichment fills description, location, skills, and FTS.
        db.apply_enriched_job(
            conn,
            "smartrecruiters:acme:1",
            {
                "title": "Python Engineer",
                "company": "Acme",
                "location": "Remote, US",
                "work_mode": "Remote",
                "job_type": "Full-time",
                "department": "Engineering",
                "salary": "$140k",
                "experience": "3+ years",
                "hr_emails": ["jobs@acme.test"],
                "skills": ["Python", "FastAPI"],
                "description": "Build FastAPI services with Python and PostgreSQL.",
                "content_hash": "hash-enriched",
            },
        )
        conn.commit()

        # Subsequent list-only sync has empty description again; enriched copy must survive.
        db.bulk_upsert_jobs(
            conn,
            sid,
            [
                {
                    "id": "smartrecruiters:acme:1",
                    "platform": "smartrecruiters",
                    "company": "Acme",
                    "title": "Python Engineer",
                    "location": "",
                    "work_mode": "Unspecified",
                    "apply_url": "https://jobs.smartrecruiters.com/acme/1",
                    "description": "",
                    "content_hash": "hash-empty",
                }
            ],
        )
        conn.commit()
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", ("smartrecruiters:acme:1",)).fetchone()
        assert row["description"] == "Build FastAPI services with Python and PostgreSQL."
        assert row["location"] == "Remote, US"
        assert row["work_mode"] == "Remote"
        assert row["salary"] == "$140k"
        assert "FastAPI" in row["skills_json"]
    finally:
        conn.close()
