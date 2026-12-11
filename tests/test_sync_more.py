"""Extra sync-engine concurrency tests (fake fetcher + isolated DB).

Covers the paths not exercised by tests/test_sync_engine.py: atomic
double-start claiming, the ``already_running`` guard in ``run_sync``,
``_broadcast`` drop-oldest behaviour, the SSE subscribe generator, and
concurrent ``sync_single_source`` calls for the same source. Slow fetches
are driven by ``asyncio.Event`` gates (created inside the running loop)
rather than sleeps, so the tests are deterministic and fast.
"""

import asyncio
import json

import pytest

import sync_engine


@pytest.fixture
def reset_sync(isolated_db, monkeypatch):
    """Reset sync globals for a test, keeping the real ``_broadcast``.

    Mirrors ``sync_env`` in tests/test_sync_engine.py, except that
    ``_broadcast`` is left intact because several tests here exercise the
    real subscriber/broadcast behaviour.
    """
    monkeypatch.setattr(sync_engine, "_SYNC_LOCK", asyncio.Lock())
    monkeypatch.setattr(sync_engine, "_SYNC_TASK", None)
    monkeypatch.setattr(sync_engine, "_LAST_PROGRESS", {"running": False})
    sync_engine._INFLIGHT_SOURCES.clear()
    sync_engine._ACTIVE_SUBSCRIBERS.clear()
    yield
    sync_engine._INFLIGHT_SOURCES.clear()
    sync_engine._ACTIVE_SUBSCRIBERS.clear()


def _insert_source(db_module, platform="custom", slug="acme", priority=10):
    """Insert one source row into the isolated DB and return its id."""
    conn = db_module.get_conn()
    try:
        cur = conn.execute(
            """
            INSERT INTO sources (platform, slug, name, board_url, priority, enabled, last_status)
            VALUES (?, ?, ?, ?, ?, ?, 'pending')
            """,
            (platform, slug, "Acme", f"https://{slug}.example.com", priority, 1),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def _slow_fetch(started, release, jobs=None):
    """Build a fake ``fetch_source`` that blocks until ``release`` is set.

    ``started`` is set as soon as the fetch is entered, giving tests a
    deterministic signal that the first run holds the sync slot / inflight.
    """
    job_list = list(jobs or [])

    async def fake_fetch(client, source):
        started.set()
        await release.wait()
        return {"status": "ok", "jobs": job_list}

    return fake_fetch


def _parse_sse_frame(frame):
    assert frame.startswith("data: ")
    return json.loads(frame[len("data: "):].strip())


def test_start_sync_double_start_second_returns_false(reset_sync, isolated_db, monkeypatch):
    _insert_source(isolated_db)

    async def scenario():
        started = asyncio.Event()
        release = asyncio.Event()
        monkeypatch.setattr(sync_engine, "fetch_source", _slow_fetch(started, release))

        assert sync_engine.start_sync(mode="fast", limit=5) is True
        task = sync_engine._SYNC_TASK
        assert task is not None
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            # First run is mid-fetch: the slot is claimed.
            assert sync_engine.start_sync(mode="fast", limit=5) is False
            assert not task.done()
        finally:
            release.set()
        result = await asyncio.wait_for(task, timeout=5)
        assert result["status"] == "done"

        # Once finished, the slot is free again (release is already set,
        # so the fake fetch returns immediately this time).
        assert sync_engine.start_sync(mode="fast", limit=5) is True
        result2 = await asyncio.wait_for(sync_engine._SYNC_TASK, timeout=5)
        assert result2["status"] == "done"

    asyncio.run(scenario())


def test_run_sync_already_running_via_lock(reset_sync, isolated_db, monkeypatch):
    _insert_source(isolated_db)

    async def scenario():
        started = asyncio.Event()
        release = asyncio.Event()
        monkeypatch.setattr(sync_engine, "fetch_source", _slow_fetch(started, release))

        task = asyncio.create_task(sync_engine.run_sync(mode="fast", limit=5))
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            result = await asyncio.wait_for(
                sync_engine.run_sync(mode="fast", limit=5), timeout=5
            )
            assert result["status"] == "already_running"
        finally:
            release.set()
        first = await asyncio.wait_for(task, timeout=5)
        assert first["status"] == "done"

    asyncio.run(scenario())


def test_broadcast_drops_oldest_when_subscriber_queue_full(reset_sync, isolated_db):
    async def scenario():
        q = asyncio.Queue(maxsize=1)
        sync_engine._ACTIVE_SUBSCRIBERS.add(q)
        try:
            first = {"running": True, "status": "running", "seq": 1}
            latest = {"running": False, "status": "done", "seq": 2}
            sync_engine._broadcast(first)
            sync_engine._broadcast(latest)

            assert sync_engine._LAST_PROGRESS == latest
            assert q.qsize() == 1
            assert q.get_nowait() == latest
        finally:
            sync_engine._ACTIVE_SUBSCRIBERS.discard(q)

    asyncio.run(scenario())


def test_subscribe_sync_events_yields_initial_then_broadcast(reset_sync, isolated_db):
    async def scenario():
        gen = sync_engine.subscribe_sync_events()
        try:
            initial = await asyncio.wait_for(gen.__anext__(), timeout=5)
            assert _parse_sse_frame(initial) == {"running": False}

            event = {"running": False, "status": "done", "seq": 99}
            sync_engine._broadcast(event)
            frame = await asyncio.wait_for(gen.__anext__(), timeout=5)
            assert _parse_sse_frame(frame) == event
        finally:
            await asyncio.wait_for(gen.aclose(), timeout=5)
        # Closing the generator unregisters its subscriber queue.
        assert sync_engine._ACTIVE_SUBSCRIBERS == set()

    asyncio.run(scenario())


def test_sync_single_source_concurrent_second_already_running(
    reset_sync, isolated_db, monkeypatch
):
    source_id = _insert_source(isolated_db)

    async def scenario():
        started = asyncio.Event()
        release = asyncio.Event()
        monkeypatch.setattr(sync_engine, "fetch_source", _slow_fetch(started, release))

        task = asyncio.create_task(sync_engine.sync_single_source(source_id))
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            second = await asyncio.wait_for(
                sync_engine.sync_single_source(source_id), timeout=5
            )
            assert second["status"] == "already_running"
        finally:
            release.set()
        first = await asyncio.wait_for(task, timeout=5)
        assert first["status"] == "ok"
        assert first["source_id"] == source_id

    asyncio.run(scenario())


def test_enrich_missing_jobs_updates_success_and_marks_empty(reset_sync, isolated_db, monkeypatch):
    conn = isolated_db.get_conn()
    try:
        cur = conn.execute(
            "INSERT INTO sources (platform, slug, name, board_url, enabled) VALUES ('teamtailor', 'acme', 'Acme', 'https://acme.teamtailor.com', 1)"
        )
        sid = cur.lastrowid
        isolated_db.bulk_upsert_jobs(
            conn,
            sid,
            [
                {
                    "id": "teamtailor:acme:1",
                    "platform": "teamtailor",
                    "company": "Acme",
                    "title": "Backend Engineer",
                    "location": "",
                    "work_mode": "Unspecified",
                    "apply_url": "https://acme.teamtailor.com/jobs/1",
                    "description": "",
                    "content_hash": "h1",
                },
                {
                    "id": "teamtailor:acme:2",
                    "platform": "teamtailor",
                    "company": "Acme",
                    "title": "Broken Posting",
                    "location": "",
                    "work_mode": "Unspecified",
                    "apply_url": "https://acme.teamtailor.com/jobs/2",
                    "description": "",
                    "content_hash": "h2",
                },
            ],
        )
        conn.commit()
    finally:
        conn.close()

    async def fake_enrich(_client, job_row):
        if job_row["id"] == "teamtailor:acme:1":
            return {
                "title": "Backend Engineer",
                "company": "Acme",
                "location": "Berlin, Germany",
                "work_mode": "Hybrid",
                "job_type": "Full-time",
                "department": "Engineering",
                "salary": "",
                "experience": "",
                "hr_emails": [],
                "skills": ["Python"],
                "description": "Python and SQLite engineering role.",
                "content_hash": "h1-enriched",
            }
        return None

    monkeypatch.setattr(sync_engine, "enrich_job_detail", fake_enrich)

    first = asyncio.run(sync_engine.enrich_missing_jobs(limit=10, concurrency=2))
    assert first == {"attempted": 2, "enriched": 1}

    # Second pass must not retry either row (job 1 has description; job 2 was stamped detail_checked_at).
    second = asyncio.run(sync_engine.enrich_missing_jobs(limit=10, concurrency=2))
    assert second == {"attempted": 0, "enriched": 0}

    conn = isolated_db.get_conn()
    try:
        r1 = conn.execute("SELECT location, description, detail_checked_at FROM jobs WHERE id = 'teamtailor:acme:1'").fetchone()
        r2 = conn.execute("SELECT description, detail_checked_at FROM jobs WHERE id = 'teamtailor:acme:2'").fetchone()
        assert r1["location"] == "Berlin, Germany"
        assert "SQLite" in r1["description"]
        assert r1["detail_checked_at"] is not None
        assert r2["description"] == ""
        assert r2["detail_checked_at"] is not None
    finally:
        conn.close()
