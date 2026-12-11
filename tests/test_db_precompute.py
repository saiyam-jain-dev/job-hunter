"""Precomputed experience columns on jobs: upsert population and migration/backfill."""

import sqlite3

import db
from tests.helpers import insert_source, make_job


def _exp_rows(conn):
    return {
        row["id"]: (row["exp_min_years"], row["exp_max_years"])
        for row in conn.execute("SELECT id, exp_min_years, exp_max_years FROM jobs")
    }


def test_fresh_upsert_populates_parsed_and_sentinel(isolated_db):
    conn = db.get_conn()
    try:
        source_id = insert_source(conn)
        parsed = make_job("test:precompute:parsed", experience="3-5 years")
        unparseable = make_job(
            "test:precompute:unparseable",
            experience="",
            description="Build Python services.",
        )
        total, changed = db.bulk_upsert_jobs(conn, source_id, [parsed, unparseable])
        assert (total, changed) == (2, 2)
        conn.commit()
        rows = _exp_rows(conn)
        assert rows[parsed["id"]] == (3, 5)
        assert rows[unparseable["id"]] == (-1, -1)
    finally:
        conn.close()


def test_description_fallback_populates_when_experience_empty(isolated_db):
    conn = db.get_conn()
    try:
        source_id = insert_source(conn)
        job = make_job(
            "test:precompute:fallback",
            experience="",
            description="We are looking for 5+ years experience in Python services.",
        )
        db.bulk_upsert_jobs(conn, source_id, [job])
        conn.commit()
        assert _exp_rows(conn)[job["id"]] == (5, 20)
    finally:
        conn.close()


def test_identical_reupsert_is_still_noop_for_fetched_at(isolated_db):
    conn = db.get_conn()
    try:
        source_id = insert_source(conn)
        job = make_job("test:precompute:noop")
        db.bulk_upsert_jobs(conn, source_id, [job])
        conn.commit()
        conn.execute(
            "UPDATE jobs SET fetched_at = '2000-01-01T00:00:00Z' WHERE id = ?", (job["id"],)
        )
        conn.commit()

        total, changed = db.bulk_upsert_jobs(conn, source_id, [job])
        conn.commit()
        assert (total, changed) == (1, 0)
        row = conn.execute(
            "SELECT fetched_at, exp_min_years, exp_max_years FROM jobs WHERE id = ?",
            (job["id"],),
        ).fetchone()
        assert row["fetched_at"] == "2000-01-01T00:00:00Z"
        assert (row["exp_min_years"], row["exp_max_years"]) == (3, 5)
    finally:
        conn.close()


def test_init_db_sets_user_version_and_exp_index_on_fresh_db(isolated_db):
    conn = db.get_conn()
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        indexes = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'jobs'"
            )
        }
        assert "idx_jobs_exp" in indexes
        columns = {row[1] for row in conn.execute("PRAGMA table_info(jobs)")}
        assert {"exp_min_years", "exp_max_years"} <= columns
    finally:
        conn.close()


def test_init_db_migrates_old_jobs_table_and_backfills(isolated_db):
    # Simulate a pre-migration database: rebuild jobs without the exp_*
    # columns via raw sqlite3 on the fixture-patched DB_PATH, seed rows that
    # init_db()/backfill must populate, then re-run init_db().
    raw = sqlite3.connect(db.DB_PATH)
    try:
        raw.executescript(
            """
            DROP TABLE IF EXISTS saved_jobs;
            DROP TABLE IF EXISTS jobs;
            CREATE TABLE jobs (
                id TEXT PRIMARY KEY,
                source_id INTEGER,
                platform TEXT NOT NULL,
                company TEXT NOT NULL,
                title TEXT NOT NULL,
                location TEXT NOT NULL DEFAULT '',
                work_mode TEXT NOT NULL DEFAULT 'Unspecified',
                job_type TEXT NOT NULL DEFAULT '',
                department TEXT NOT NULL DEFAULT '',
                salary TEXT NOT NULL DEFAULT '',
                experience TEXT NOT NULL DEFAULT '',
                apply_url TEXT NOT NULL,
                source_url TEXT NOT NULL DEFAULT '',
                hr_emails TEXT NOT NULL DEFAULT '[]',
                has_hr_email INTEGER NOT NULL DEFAULT 0,
                skills_json TEXT NOT NULL DEFAULT '[]',
                description TEXT NOT NULL DEFAULT '',
                content_hash TEXT NOT NULL,
                posted_at TEXT NOT NULL DEFAULT '',
                fetched_at TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1
            );
            INSERT INTO jobs (id, platform, company, title, experience, apply_url, description, content_hash, fetched_at)
            VALUES ('old:parsed', 'test', 'Acme', 'Software Engineer', '3-5 years', 'https://acme.example.com/apply', '', 'hash-old-parsed', '2000-01-01T00:00:00Z');
            INSERT INTO jobs (id, platform, company, title, experience, apply_url, description, content_hash, fetched_at)
            VALUES ('old:fallback', 'test', 'Acme', 'Software Engineer', '', 'https://acme.example.com/apply', 'We are looking for 5+ years experience in Python services.', 'hash-old-fallback', '2000-01-01T00:00:00Z');
            INSERT INTO jobs (id, platform, company, title, experience, apply_url, description, content_hash, fetched_at)
            VALUES ('old:none', 'test', 'Acme', 'Software Engineer', '', 'https://acme.example.com/apply', 'Build Python services.', 'hash-old-none', '2000-01-01T00:00:00Z');
            """
        )
        raw.commit()
    finally:
        raw.close()

    db.init_db()

    conn = db.get_conn()
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(jobs)")}
        assert {"exp_min_years", "exp_max_years"} <= columns
        assert _exp_rows(conn) == {
            "old:parsed": (3, 5),
            "old:fallback": (5, 20),
            "old:none": (-1, -1),
        }
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        indexes = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'jobs'"
            )
        }
        assert "idx_jobs_exp" in indexes
    finally:
        conn.close()

    # Backfill is idempotent: a second init_db() leaves values untouched.
    db.init_db()
    conn = db.get_conn()
    try:
        assert _exp_rows(conn) == {
            "old:parsed": (3, 5),
            "old:fallback": (5, 20),
            "old:none": (-1, -1),
        }
    finally:
        conn.close()
