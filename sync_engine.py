"""High-concurrency async sync engine with ETag caching, SSE streaming, and daily scheduler."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from sqlite3 import Connection
from typing import Any, AsyncIterator

import httpx

from connectors import enrich_job_detail, fetch_source
from db import (
    apply_enriched_job,
    bulk_upsert_jobs,
    close_missing_jobs,
    get_conn,
    get_due_sources,
    mark_detail_checked,
    update_source_after_fetch,
    utc_iso,
)

_SYNC_LOCK = asyncio.Lock()
_SYNC_START_LOCK = threading.Lock()
_SYNC_TASK: asyncio.Task[dict[str, Any]] | None = None
_INFLIGHT_SOURCES: set[int] = set()
_ACTIVE_SUBSCRIBERS: set[asyncio.Queue[dict[str, Any]]] = set()
_LAST_PROGRESS: dict[str, Any] = {"running": False}
_COMPLETE_SNAPSHOT_PLATFORMS = {"ashby", "greenhouse", "lever"}
logger = logging.getLogger(__name__)


def get_sync_state() -> dict[str, Any]:
    return dict(_LAST_PROGRESS)


def _broadcast(event: dict[str, Any]) -> None:
    global _LAST_PROGRESS
    _LAST_PROGRESS = event
    for q in list(_ACTIVE_SUBSCRIBERS):
        if q.full():
            q.get_nowait()
        q.put_nowait(event)


async def subscribe_sync_events() -> AsyncIterator[str]:
    """Yield SSE frames for live sync progress in the UI."""
    q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=1)
    _ACTIVE_SUBSCRIBERS.add(q)
    try:
        yield f"data: {json.dumps(_LAST_PROGRESS)}\n\n"
        while True:
            try:
                ev = await asyncio.wait_for(q.get(), timeout=20.0)
                yield f"data: {json.dumps(ev)}\n\n"
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"
    finally:
        _ACTIVE_SUBSCRIBERS.discard(q)


def _make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(12.0, connect=5.0),
        # Swappable pools sized for small VMs: 60 concurrent fetches with
        # 100 sockets and multi-MB HTML bodies thrash a 1 GB box.
        limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        follow_redirects=True,
    )


async def _fetch_result(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    try:
        return await fetch_source(client, source)
    except Exception as exc:
        return {"status": "error", "error": str(exc)}


def _apply_source_result(
    conn: Connection, source: dict[str, Any], result: dict[str, Any],
) -> tuple[int, int, int]:
    source_id = source["id"]
    status = result.get("status", "error")
    job_count = source["job_count"]
    changed = closed = 0
    if status == "ok":
        jobs = result.get("jobs", [])
        job_count, changed = bulk_upsert_jobs(conn, source_id, jobs)
        if source["platform"] in _COMPLETE_SNAPSHOT_PLATFORMS:
            closed = close_missing_jobs(conn, source_id, {job["id"] for job in jobs})
    elif status == "gone" and source["platform"] in _COMPLETE_SNAPSHOT_PLATFORMS:
        closed = close_missing_jobs(conn, source_id, set())
        job_count = 0

    update_source_after_fetch(
        conn,
        source_id,
        status,
        job_count=job_count,
        etag=result.get("etag"),
        last_modified=result.get("last_modified"),
        error=result.get("error"),
        current_fail_streak=source["fail_streak"],
    )
    return job_count, changed, closed


def _load_source_row(source_id: int) -> dict[str, Any] | None:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def _commit_source_result(source: dict[str, Any], result: dict[str, Any]) -> tuple[int, int, int]:
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        counts = _apply_source_result(conn, source, result)
        conn.commit()
        return counts
    finally:
        conn.close()


def _write_pending_writes(batch: list[tuple[dict[str, Any], dict[str, Any]]]) -> tuple[int, int]:
    conn = get_conn()
    changed_here = closed_here = 0
    try:
        conn.execute("BEGIN IMMEDIATE")
        for src, res in batch:
            _, changed, closed = _apply_source_result(conn, src, res)
            changed_here += changed
            closed_here += closed
        conn.commit()
    finally:
        conn.close()
    return changed_here, closed_here


def _begin_sync_run(mode: str, batch_limit: int, inflight: set[int]) -> tuple[list[dict[str, Any]], int | None]:
    conn = get_conn()
    try:
        sources = [
            src
            for src in get_due_sources(conn, limit=batch_limit, include_bulk=True)
            if src["id"] not in inflight
        ]
        cur = conn.execute(
            "INSERT INTO sync_runs (mode, status, started_at) VALUES (?, 'running', ?)",
            (mode, utc_iso()),
        )
        conn.commit()
        return sources, cur.lastrowid
    finally:
        conn.close()


def _finish_sync_run(
    run_id: int,
    summary: dict[str, Any],
    checked: int,
    not_modified: int,
    jobs_upserted: int,
    errors: int,
) -> None:
    conn = get_conn()
    try:
        conn.execute(
            """
            UPDATE sync_runs
            SET status = ?, finished_at = ?, sources_checked = ?,
                sources_not_modified = ?, jobs_upserted = ?, errors = ?, duration_ms = ?
            WHERE id = ?
            """,
            (
                summary["status"], utc_iso(), checked, not_modified, jobs_upserted,
                errors, summary["elapsed_ms"], run_id,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def _read_schedule_state() -> tuple[bool, str | None]:
    conn = get_conn()
    try:
        has_jobs = conn.execute(
            "SELECT 1 FROM jobs WHERE is_active = 1 AND platform != 'manual' LIMIT 1"
        ).fetchone()
        last_run = conn.execute(
            "SELECT finished_at FROM sync_runs WHERE status = 'done' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return bool(has_jobs), (last_run["finished_at"] if last_run else None)
    finally:
        conn.close()


async def sync_single_source(source_id: int) -> dict[str, Any]:
    """Fetch and upsert one specific career board."""
    source = await asyncio.to_thread(_load_source_row, source_id)
    if not source:
        return {"status": "not_found", "error": "Source not found"}

    if source["platform"] == "manual":
        return {"status": "error", "error": "Manually added jobs do not have a career board"}
    if source_id in _INFLIGHT_SOURCES:
        return {"status": "already_running", "error": "This career board is already being checked"}
    _INFLIGHT_SOURCES.add(source_id)

    t0 = time.perf_counter()
    try:
        async with _make_client() as client:
            result = await _fetch_result(client, source)
        job_count, changed, closed = await asyncio.to_thread(_commit_source_result, source, result)
    finally:
        _INFLIGHT_SOURCES.discard(source_id)

    return {
        "status": result.get("status", "error"),
        "source_id": source_id,
        "company": source["name"],
        "platform": source["platform"],
        "jobs_found": job_count if result.get("status") in ("ok", "not_modified") else 0,
        "jobs_changed": changed,
        "jobs_closed": closed,
        "duration_ms": int((time.perf_counter() - t0) * 1000),
        "error": result.get("error") or ("This career board is no longer available" if result.get("status") == "gone" else None),
    }


def start_sync(mode: str = "fast", limit: int | None = None) -> bool:
    """Reserve the sync slot before yielding back to the API or scheduler."""
    global _SYNC_TASK
    # Hold a threading lock across check+create_task so concurrent callers
    # from different threads cannot both claim the slot. The lock is only
    # held for this synchronous section (no await), so it never blocks the
    # event loop beyond creating the task.
    with _SYNC_START_LOCK:
        if _SYNC_LOCK.locked() or (_SYNC_TASK and not _SYNC_TASK.done()):
            return False
        _SYNC_TASK = asyncio.create_task(run_sync(mode=mode, limit=limit))
        return True


async def stop_sync() -> None:
    if _SYNC_TASK and not _SYNC_TASK.done():
        _SYNC_TASK.cancel()
        with suppress(asyncio.CancelledError):
            await _SYNC_TASK


def get_enrich_limit(mode: str = "fast") -> int:
    """Jobs to backfill descriptions/locations for per sync (0 disables)."""
    default = 40 if mode == "fast" else 150
    raw = os.environ.get("JH_ENRICH_LIMIT", "").strip()
    if not raw:
        return default
    try:
        return max(0, int(raw))
    except ValueError:
        return default


def get_enrich_concurrency() -> int:
    raw = os.environ.get("JH_ENRICH_CONCURRENCY", "").strip()
    if not raw:
        return 4
    try:
        return max(1, int(raw))
    except ValueError:
        return 4


def _load_jobs_to_enrich(limit: int) -> list[dict[str, Any]]:
    if limit <= 0:
        return []
    conn = get_conn()
    try:
        rows = conn.execute(
            """
            SELECT id, platform, company, title, location, work_mode, job_type,
                   department, salary, experience, apply_url, skills_json
            FROM jobs
            WHERE is_active = 1
              AND COALESCE(TRIM(description), '') = ''
              AND detail_checked_at IS NULL
              AND apply_url LIKE 'http%'
            ORDER BY posted_at DESC, fetched_at DESC, id ASC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _save_enrichment_batch(
    enriched_pairs: list[tuple[str, dict[str, Any]]], failed_ids: list[str]
) -> int:
    if not enriched_pairs and not failed_ids:
        return 0
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        now = utc_iso()
        for job_id, enriched in enriched_pairs:
            apply_enriched_job(conn, job_id, enriched, checked_at=now)
        mark_detail_checked(conn, failed_ids, checked_at=now)
        conn.commit()
        return len(enriched_pairs)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


async def enrich_missing_jobs(
    limit: int | None = None, concurrency: int | None = None
) -> dict[str, int]:
    """Backfill descriptions/locations for list-only jobs in small, VM-safe batches."""
    batch_limit = get_enrich_limit("fast") if limit is None else max(0, limit)
    if batch_limit <= 0:
        return {"attempted": 0, "enriched": 0}
    rows = await asyncio.to_thread(_load_jobs_to_enrich, batch_limit)
    if not rows:
        return {"attempted": 0, "enriched": 0}

    max_workers = get_enrich_concurrency() if concurrency is None else max(1, concurrency)
    sem = asyncio.Semaphore(max_workers)
    enriched_pairs: list[tuple[str, dict[str, Any]]] = []
    failed_ids: list[str] = []

    async def _one(client: httpx.AsyncClient, row: dict[str, Any]) -> None:
        async with sem:
            try:
                res = await enrich_job_detail(client, row)
            except Exception:
                res = None
        if res:
            enriched_pairs.append((row["id"], res))
        else:
            failed_ids.append(row["id"])

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(6.0, connect=3.0),
        limits=httpx.Limits(max_connections=max_workers * 2, max_keepalive_connections=max_workers),
    ) as client:
        await asyncio.gather(*(_one(client, r) for r in rows))

    saved = await asyncio.to_thread(_save_enrichment_batch, enriched_pairs, failed_ids)
    return {"attempted": len(rows), "enriched": saved}


async def run_sync(mode: str = "fast", limit: int | None = None) -> dict[str, Any]:
    """Run a concurrent sync batch with conditional HTTP caching & batched SQLite commits."""
    if _SYNC_LOCK.locked():
        return {**_LAST_PROGRESS, "status": "already_running"}

    async with _SYNC_LOCK:
        batch_limit = limit or (85 if mode == "fast" else 400)
        # JH_SYNC_CONCURRENCY caps parallel source fetches. Defaults are
        # deliberately small (10/15): this app is typically deployed on
        # a 1 GB free VM, where 60-way fetching + HTML parsing starves
        # API responses. Raise it on bigger machines via env.
        try:
            concurrency = max(1, int(os.environ.get("JH_SYNC_CONCURRENCY", "")))
        except ValueError:
            concurrency = 10 if mode == "fast" else 15
        t0 = time.perf_counter()
        run_id = None
        sources = []
        checked = not_modified = jobs_upserted = jobs_closed = errors = 0
        pending_writes: list[tuple[dict[str, Any], dict[str, Any]]] = []

        def _progress(status: str, message: str) -> dict[str, Any]:
            return {
                "running": status == "running",
                "status": status,
                "mode": mode,
                "checked": checked,
                "total": len(sources),
                "not_modified": not_modified,
                "jobs_upserted": jobs_upserted,
                "jobs_closed": jobs_closed,
                "errors": errors,
                "elapsed_ms": int((time.perf_counter() - t0) * 1000),
                "message": message,
            }

        summary: dict[str, Any] | None = None
        sem = asyncio.Semaphore(concurrency)

        async def _worker(client: httpx.AsyncClient, src: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
            async with sem:
                return src, await _fetch_result(client, src)

        async def _flush_writes() -> None:
            nonlocal jobs_upserted, jobs_closed
            if not pending_writes:
                return
            batch = list(pending_writes)
            pending_writes.clear()
            changed_here, closed_here = await asyncio.to_thread(_write_pending_writes, batch)
            jobs_upserted += changed_here
            jobs_closed += closed_here

        try:
            sources, run_id = await asyncio.to_thread(
                _begin_sync_run, mode, batch_limit, set(_INFLIGHT_SOURCES)
            )

            _INFLIGHT_SOURCES.update(src["id"] for src in sources)
            _broadcast(_progress("running", f"Checking {len(sources)} career boards."))

            if sources:
                async with _make_client() as client:
                    tasks = [asyncio.create_task(_worker(client, src)) for src in sources]
                    try:
                        for future in asyncio.as_completed(tasks):
                            src, result = await future
                            checked += 1
                            status = result.get("status", "error")
                            not_modified += status == "not_modified"
                            errors += status == "error"
                            pending_writes.append((src, result))
                            if len(pending_writes) >= 10 or src["priority"] >= 80 or checked == len(sources):
                                await _flush_writes()
                                _broadcast(_progress("running", f"Checked {src['name']}."))
                    finally:
                        for task in tasks:
                            if not task.done():
                                task.cancel()
                        await asyncio.gather(*tasks, return_exceptions=True)

            jobs_enriched = 0
            enrich_limit = get_enrich_limit(mode)
            if enrich_limit > 0 and not (errors and errors == checked):
                try:
                    enrich_res = await enrich_missing_jobs(limit=enrich_limit)
                    jobs_enriched = enrich_res["enriched"]
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("Background job detail enrichment failed")

            if errors and errors == checked:
                summary = _progress("error", "Career boards could not be checked. Try again.")
            elif not sources and not jobs_enriched:
                summary = _progress("done", "No career boards are due to be checked.")
            else:
                extra = f", {jobs_enriched} details enriched" if jobs_enriched else ""
                summary = _progress(
                    "done", f"{checked} boards checked, {jobs_upserted} jobs updated, {jobs_closed} closed{extra}."
                )
        except asyncio.CancelledError:
            summary = _progress("cancelled", "Career board update stopped.")
            raise
        except Exception:
            logger.exception("Career board sync failed")
            summary = _progress("error", "Career board update could not finish. Try again.")
        finally:
            _INFLIGHT_SOURCES.difference_update(src["id"] for src in sources)
            if summary is None:  # BaseException path (e.g. KeyboardInterrupt)
                summary = _progress("error", "Career board update could not finish. Try again.")
            # Broadcast BEFORE any await: during cancellation an awaited DB
            # write could be interrupted and subscribers would be stuck
            # showing "running" forever.
            _broadcast(summary)
            if run_id is not None:
                try:
                    # Shielded so a cancellation arriving here cannot abort
                    # the (already running, uncancellable) worker thread's
                    # write, leaving the sync_runs row stuck at 'running'.
                    await asyncio.shield(
                        asyncio.to_thread(
                            _finish_sync_run, run_id, summary, checked, not_modified,
                            jobs_upserted, errors,
                        )
                    )
                except Exception:
                    logger.exception("Could not record the career board sync result")
        return summary


def get_sync_interval_seconds() -> int:
    """Scheduler interval, read lazily so a .env value loaded after import
    (server lifespan) still takes effect; malformed values fall back.
    Default 30 min: most ATS boards change daily, and re-syncing every
    5 min keeps a small VM permanently busy serving stale-ish data."""
    try:
        return max(60, int(os.environ.get("JH_SYNC_INTERVAL_SECONDS", "1800")))
    except ValueError:
        return 1800


SYNC_INTERVAL_SECONDS = get_sync_interval_seconds()


def get_sync_limit() -> int:
    """Sources per scheduled sync (JH_SYNC_LIMIT, default 85). Small VMs
    should lower this together with JH_SYNC_CONCURRENCY/INTERVAL so a
    sync batch doesn't saturate CPU/disk and starve API responses."""
    try:
        return max(1, int(os.environ.get("JH_SYNC_LIMIT", "85")))
    except ValueError:
        return 85


async def daily_scheduler_loop() -> None:
    """Automatically run an initial sync if DB is empty, then refresh every 5 minutes."""
    await asyncio.sleep(2.0)
    while True:
        try:
            has_jobs, last_finished = await asyncio.to_thread(_read_schedule_state)

            should_run = not has_jobs or not last_finished
            if not should_run and last_finished:
                try:
                    last_dt = datetime.fromisoformat(last_finished.replace("Z", "+00:00"))
                    if datetime.now(timezone.utc) - last_dt >= timedelta(seconds=get_sync_interval_seconds()):
                        should_run = True
                except (ValueError, TypeError):
                    # Malformed or naive timestamp: treat as due rather than
                    # raising (and logging) every scheduler poll forever.
                    should_run = True

            if should_run:
                start_sync(mode="fast", limit=get_sync_limit())
        except Exception:
            logger.exception("Could not schedule the career board sync")

        await asyncio.sleep(30)


if __name__ == "__main__":
    import argparse
    from db import init_db

    parser = argparse.ArgumentParser(description="Run JobHunter sync")
    parser.add_argument("--mode", choices=("fast", "deep"), default="fast")
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    init_db()
    result = asyncio.run(run_sync(mode=args.mode, limit=args.limit))
    print(json.dumps(result, indent=2))
    if result["status"] == "error":
        raise SystemExit(1)

