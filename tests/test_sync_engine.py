"""Sync-engine tests using a fake fetcher and the isolated database."""

import asyncio

import pytest

import db
import sync_engine
from tests.helpers import insert_source, make_job


def test_sync_knobs_honour_env(monkeypatch):
    monkeypatch.delenv("JH_SYNC_INTERVAL_SECONDS", raising=False)
    monkeypatch.delenv("JH_SYNC_LIMIT", raising=False)
    assert sync_engine.get_sync_interval_seconds() == 1800
    assert sync_engine.get_sync_limit() == 85

    monkeypatch.setenv("JH_SYNC_INTERVAL_SECONDS", "21600")
    monkeypatch.setenv("JH_SYNC_LIMIT", "25")
    assert sync_engine.get_sync_interval_seconds() == 21600
    assert sync_engine.get_sync_limit() == 25

    monkeypatch.setenv("JH_SYNC_INTERVAL_SECONDS", "not-a-number")
    monkeypatch.setenv("JH_SYNC_LIMIT", "0")
    assert sync_engine.get_sync_interval_seconds() == 1800
    assert sync_engine.get_sync_limit() == 1


@pytest.fixture
def sync_env(isolated_db, monkeypatch):
    """Reset sync globals and capture broadcasts for assertions."""
    monkeypatch.setattr(sync_engine, "_SYNC_LOCK", asyncio.Lock())
    monkeypatch.setattr(sync_engine, "_SYNC_TASK", None)
    sync_engine._INFLIGHT_SOURCES.clear()
    sync_engine._ACTIVE_SUBSCRIBERS.clear()
    events = []
    monkeypatch.setattr(sync_engine, "_broadcast", lambda event: events.append(event))
    return events


def test_run_sync_writes_jobs_and_broadcasts_done_once(sync_env, isolated_db, monkeypatch):
    conn = isolated_db.get_conn()
    try:
        insert_source(conn, platform="greenhouse", slug="acme", priority=90)
        conn.commit()
    finally:
        conn.close()

    jobs = [make_job(f"greenhouse:acme:{index}", platform="greenhouse") for index in range(150)]

    async def fake_fetch(client, source):
        return {"status": "ok", "jobs": jobs, "etag": 'W/"1"'}

    monkeypatch.setattr(sync_engine, "fetch_source", fake_fetch)

    result = asyncio.run(sync_engine.run_sync(mode="fast", limit=5))

    assert result["status"] == "done"
    assert result["jobs_upserted"] == 150
    assert result["errors"] == 0

    done_events = [event for event in sync_env if event.get("status") == "done"]
    assert len(done_events) == 1
    assert done_events[0]["running"] is False
    # The removed flush broadcast always claimed "0 pending writes" and could fake completion.
    assert not any("Flushed" in (event.get("message") or "") for event in sync_env)

    conn = isolated_db.get_conn()
    try:
        assert conn.execute("SELECT COUNT(*) FROM jobs WHERE is_active = 1").fetchone()[0] == 150
        run = conn.execute("SELECT status, jobs_upserted FROM sync_runs ORDER BY id DESC LIMIT 1").fetchone()
        assert (run["status"], run["jobs_upserted"]) == ("done", 150)
    finally:
        conn.close()


def test_sync_single_source_writes_jobs(sync_env, isolated_db, monkeypatch):
    conn = isolated_db.get_conn()
    try:
        source_id = insert_source(conn, platform="custom", slug="acme", priority=10)
        conn.commit()
    finally:
        conn.close()

    jobs = [
        make_job("custom:acme:1", platform="custom"),
        make_job("custom:acme:2", platform="custom", title="Data Engineer"),
    ]

    async def fake_fetch(client, source):
        return {"status": "ok", "jobs": jobs}

    monkeypatch.setattr(sync_engine, "fetch_source", fake_fetch)

    result = asyncio.run(sync_engine.sync_single_source(source_id))
    assert result["status"] == "ok"
    assert result["jobs_found"] == 2
    assert result["jobs_changed"] == 2

    conn = isolated_db.get_conn()
    try:
        assert conn.execute("SELECT COUNT(*) FROM jobs WHERE source_id = ?", (source_id,)).fetchone()[0] == 2
        assert conn.execute("SELECT last_status FROM sources WHERE id = ?", (source_id,)).fetchone()[0] == "ok"
    finally:
        conn.close()


def test_sync_single_source_records_errors_with_backoff(sync_env, isolated_db, monkeypatch):
    conn = isolated_db.get_conn()
    try:
        source_id = insert_source(conn, platform="custom", slug="broken", priority=10)
        conn.commit()
    finally:
        conn.close()

    async def fake_fetch(client, source):
        return {"status": "error", "error": "HTTP 500"}

    monkeypatch.setattr(sync_engine, "fetch_source", fake_fetch)

    result = asyncio.run(sync_engine.sync_single_source(source_id))
    assert result["status"] == "error"
    assert result["error"] == "HTTP 500"

    conn = isolated_db.get_conn()
    try:
        row = conn.execute("SELECT last_status, last_error, fail_streak FROM sources WHERE id = ?", (source_id,)).fetchone()
        assert (row["last_status"], row["last_error"], row["fail_streak"]) == ("error", "HTTP 500", 1)
    finally:
        conn.close()
