"""Isolated tests for the accounts module (auth, notifications, applications)."""

import sqlite3

import pytest

import accounts
import db
from tests.helpers import insert_source, make_job


def _conn():
    return db.get_conn()


def _job(conn, job_id="test:acct:1", title="Python Engineer", description="Python and AWS"):
    source_id = insert_source(conn, platform="test", slug=job_id.replace(":", "-"))
    db.bulk_upsert_jobs(
        conn,
        source_id,
        [make_job(job_id, title=title, description=description)],
    )
    conn.commit()
    conn.execute("UPDATE jobs SET fetched_at = '2999-01-01T00:00:00Z' WHERE id = ?", (job_id,))
    conn.commit()
    return job_id


def test_password_hash_roundtrip_and_validation():
    stored = accounts.hash_password("correct horse battery")
    assert stored.startswith("pbkdf2_sha256$")
    assert accounts.verify_password("correct horse battery", stored) is True
    assert accounts.verify_password("wrong password", stored) is False
    assert accounts.verify_password("anything", "not-a-valid-hash") is False
    with pytest.raises(ValueError):
        accounts.hash_password("short")


def test_user_lifecycle_and_normalized_email(isolated_db):
    conn = _conn()
    try:
        user = accounts.create_user(conn, "  Jane@Acme.COM ", "supersecret", "Jane")
        assert user["email"] == "jane@acme.com"
        assert user["name"] == "Jane"
        assert "password_hash" not in user

        with pytest.raises(ValueError):
            accounts.create_user(conn, "jane@acme.com", "anotherpass", "Dup")
        with pytest.raises(ValueError):
            accounts.create_user(conn, "not-an-email", "anotherpass")

        assert accounts.authenticate(conn, "jane@acme.com", "supersecret") is not None
        assert accounts.authenticate(conn, "jane@acme.com", "wrongpass") is None
        assert accounts.authenticate(conn, "missing@acme.com", "supersecret") is None
    finally:
        conn.close()


def test_first_created_user_is_admin_second_is_not(isolated_db):
    conn = _conn()
    try:
        first = accounts.create_user(conn, "admin@acme.com", "supersecret", "Admin")
        second = accounts.create_user(conn, "regular@acme.com", "supersecret", "Regular")
        assert first["is_admin"] is True
        assert second["is_admin"] is False
        assert "password_hash" not in first

        # public_user (via authenticate) also carries the flag through.
        assert accounts.authenticate(conn, "admin@acme.com", "supersecret")["is_admin"] is True
        assert accounts.authenticate(conn, "regular@acme.com", "supersecret")["is_admin"] is False
    finally:
        conn.close()


def test_ensure_schema_promotes_earliest_user_without_is_admin_column():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    try:
        # Minimal tables that ensure_schema / SCHEMA_SQL touch.
        conn.execute("CREATE TABLE jobs (id TEXT PRIMARY KEY)")
        conn.execute("CREATE TABLE resumes (id INTEGER PRIMARY KEY)")  # no user_id yet
        # Legacy users table predates the is_admin column.
        conn.execute(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL DEFAULT '',
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        stored = accounts.hash_password("supersecret")
        for email in ("oldest@acme.com", "newer@acme.com"):
            conn.execute(
                "INSERT INTO users (email, password_hash, created_at) VALUES (?, ?, ?)",
                (email, stored, accounts.utc_iso()),
            )
        conn.commit()

        accounts.ensure_schema(conn)

        rows = conn.execute("SELECT * FROM users ORDER BY id").fetchall()
        assert [accounts.public_user(row)["is_admin"] for row in rows] == [True, False]

        # Idempotent: a second run must not promote the newer user too.
        accounts.ensure_schema(conn)
        rows = conn.execute("SELECT * FROM users ORDER BY id").fetchall()
        assert [accounts.public_user(row)["is_admin"] for row in rows] == [True, False]

        # Fresh schemas no longer create the legacy sessions table.
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")
        }
        assert "sessions" not in tables
    finally:
        conn.close()


def test_saved_searches_and_notifications(isolated_db):
    conn = _conn()
    try:
        user = accounts.create_user(conn, "searches@acme.com", "supersecret")
        search = accounts.add_saved_search(
            conn, user["id"], name="Python roles", query="Python", work_mode="Remote"
        )
        assert search["query"] == "Python"
        assert [item["id"] for item in accounts.list_saved_searches(conn, user["id"])] == [search["id"]]

        # No matching job yet -> no notification.
        assert accounts.list_notifications(conn, user["id"]) == {"items": [], "unread": 0}

        # A new matching job was fetched after the search was saved.
        _job(conn, job_id="test:acct:notify", title="Python Developer", description="Python services")
        listing = accounts.list_notifications(conn, user["id"])
        assert listing["unread"] == 1
        assert len(listing["items"]) == 1
        assert "Python roles" in listing["items"][0]["title"]
        assert listing["items"][0]["search_id"] == search["id"]

        # A second read should not duplicate the notification.
        assert accounts.list_notifications(conn, user["id"])["unread"] == 1

        assert accounts.mark_notifications_read(conn, user["id"]) == 1
        after = accounts.list_notifications(conn, user["id"])
        assert after["unread"] == 0
        assert after["items"][0]["read_at"] is not None

        assert accounts.delete_saved_search(conn, user["id"], search["id"]) is True
        assert accounts.list_saved_searches(conn, user["id"]) == []
    finally:
        conn.close()


def test_applications_are_per_user_and_merge_notes(isolated_db):
    conn = _conn()
    try:
        alice = accounts.create_user(conn, "alice@acme.com", "supersecret")
        bob = accounts.create_user(conn, "bob@acme.com", "supersecret")
        job_id = _job(conn)

        first = accounts.upsert_application(conn, alice["id"], job_id, status="prepared", notes="Tailored CV ready")
        assert first["status"] == "prepared"
        assert first["notes"] == "Tailored CV ready"
        assert first["applied_at"] is None

        second = accounts.upsert_application(conn, alice["id"], job_id, status="applied")
        assert second["status"] == "applied"
        assert second["notes"] == "Tailored CV ready"  # notes are preserved
        assert second["applied_at"] is not None

        listed = accounts.list_applications(conn, alice["id"])
        assert len(listed) == 1
        assert listed[0]["title"] == "Python Engineer"
        assert listed[0]["company"] == "Acme"

        # Bob has no application for the same job.
        assert accounts.list_applications(conn, bob["id"]) == []

        assert accounts.delete_application(conn, bob["id"], first["id"]) is False
        assert accounts.delete_application(conn, alice["id"], first["id"]) is True
        assert accounts.list_applications(conn, alice["id"]) == []
    finally:
        conn.close()


def test_unknown_status_falls_back_to_prepared(isolated_db):
    conn = _conn()
    try:
        user = accounts.create_user(conn, "status@acme.com", "supersecret")
        job_id = _job(conn)
        app = accounts.upsert_application(conn, user["id"], job_id, status="bogus")
        assert app["status"] == "prepared"
    finally:
        conn.close()


def test_refresh_notifications_dedupe_and_watermark(isolated_db):
    conn = _conn()
    try:
        user = accounts.create_user(conn, "dedupe@acme.com", "supersecret")
        search = accounts.add_saved_search(conn, user["id"], name="Py", query="Python", work_mode="Remote")

        # No matching job yet.
        assert accounts.list_notifications(conn, user["id"]) == {"items": [], "unread": 0}

        # A matching job is added after the search was saved.
        _job(conn, job_id="test:dedupe:1", title="Python Developer", description="Python services")
        first = accounts.list_notifications(conn, user["id"])
        assert first["unread"] == 1
        assert len(first["items"]) == 1
        notified = conn.execute("SELECT COUNT(*) FROM notified_jobs").fetchone()[0]
        assert notified == 1

        # A second check must not re-notify the same (search, job) pair.
        second = accounts.list_notifications(conn, user["id"])
        assert second["unread"] == 1
        assert len(second["items"]) == 1
        notified = conn.execute("SELECT COUNT(*) FROM notified_jobs").fetchone()[0]
        assert notified == 1

        # Marking read clears unread without re-notifying on the next check.
        accounts.mark_notifications_read(conn, user["id"])
        assert accounts.list_notifications(conn, user["id"])["unread"] == 0

        # A brand-new matching job in a later second does notify again.
        _job(conn, job_id="test:dedupe:2", title="Python Engineer", description="Python")
        third = accounts.list_notifications(conn, user["id"])
        assert third["unread"] == 1
        assert len(third["items"]) == 2
    finally:
        conn.close()
