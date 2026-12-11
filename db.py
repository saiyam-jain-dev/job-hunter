"""High-speed SQLite WAL + FTS5 storage layer for JobHunter."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from extractors import extract_experience, parse_experience_years

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
# JH_DB_PATH lets a deployment point SQLite at a mounted persistent disk
# (e.g. Render paid disk, a VM volume); unset keeps the local default.
DB_PATH = Path(os.environ.get("JH_DB_PATH", "").strip() or DATA_DIR / "jobhunter.db")
SLUGS_PATH = DATA_DIR / "slugs.json"

# Prioritized platforms with verified single-request JSON/HTML coverage.
# Any platform listed here is enabled automatically on the next startup for
# sources that have never been fetched (last_status = 'pending').
FAST_ATS_PLATFORMS = (
    "greenhouse",
    "lever",
    "ashby",
    "workable",
    "recruitee",
    "pinpoint",
    "personio",
    "breezy",
    "smartrecruiters",
    "bamboohr",
    "workday",
    "teamtailor",
    # Round 2: verified live JSON APIs
    "eightfold",
    "jibe",
    "oraclecloud",
    # Round 2: verified server-rendered boards
    "softgarden",
    "jazzhr",
    "jobvite",
    "jobscore",
    "icims",
    "successfactors",
)

BULK_PORTAL_SOURCES = (
    ("himalayas", "global", "Himalayas Remote Jobs", "https://himalayas.app/jobs", 100),
    ("jobicy", "global", "Jobicy Remote Jobs", "https://jobicy.com", 100),
    ("remotive", "global", "Remotive Jobs", "https://remotive.com", 100),
    ("arbeitnow", "global", "Arbeitnow Job Board", "https://www.arbeitnow.com", 100),
    ("remoteok", "global", "RemoteOK Jobs", "https://remoteok.com", 100),
    ("instahyre", "india", "Instahyre India Tech Jobs", "https://www.instahyre.com/search-jobs/", 95),
    ("cutshort", "india", "Cutshort India Tech & Startup Jobs", "https://cutshort.io/jobs", 95),
    ("internshala", "india", "Internshala India Jobs & Internships", "https://internshala.com/jobs/", 95),
    ("hasjob", "india", "Hasjob India Tech Board", "https://hasjob.co/", 90),
    ("freshersworld", "india", "Freshersworld India Jobs", "https://www.freshersworld.com/jobs/jobsearch/software-developer-jobs", 90),
    ("workingnomads", "global", "Working Nomads Remote Jobs", "https://www.workingnomads.com/jobs", 95),
    ("hnjobs", "global", "Hacker News YC Jobs", "https://news.ycombinator.com/jobs", 95),
)

# Live bulk portals refresh every 5 minutes (ETag/304 makes this cheap).
BULK_LIVE_PLATFORMS = frozenset(
    {
        "himalayas", "jobicy", "remotive", "arbeitnow", "remoteok",
        "instahyre", "cutshort", "internshala", "hasjob", "freshersworld",
        "workingnomads", "hnjobs",
    }
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_iso(dt: datetime | None = None) -> str:
    return (dt or utc_now()).strftime("%Y-%m-%dT%H:%M:%SZ")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, ""))
    except (TypeError, ValueError):
        return default


def get_conn() -> sqlite3.Connection:
    """Open a tuned WAL-mode SQLite connection for fast concurrent reads & batch writes.

    Cache/mmap sizes are per-connection and env-tunable
    (JH_SQLITE_CACHE_KIB negative = KiB, JH_SQLITE_MMAP_BYTES,
    JH_SQLITE_TIMEOUT_SECONDS). Defaults assume a small VM: the old
    64 MB cache x many threadpool connections + 256 MB mmap each can
    exhaust a 1 GB box. Busy timeout also bounds how long a request
    waits on a locked DB (fail fast -> UI retry beats a 60s hang).
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    timeout = max(1, _env_int("JH_SQLITE_TIMEOUT_SECONDS", 10))
    cache_kib = _env_int("JH_SQLITE_CACHE_KIB", -16384)
    mmap_bytes = max(0, _env_int("JH_SQLITE_MMAP_BYTES", 67108864))
    conn = sqlite3.connect(DB_PATH, timeout=float(timeout), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA temp_store = MEMORY;")
    conn.execute(f"PRAGMA mmap_size = {mmap_bytes};")
    conn.execute(f"PRAGMA cache_size = {cache_kib};")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, decl: str) -> None:
    columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


def _experience_years(experience: str | None, description: str | None) -> tuple[int, int]:
    """Return concrete (min, max) experience years, or (-1, -1) when unparseable."""
    parsed = parse_experience_years(experience)
    if parsed is None and description:
        parsed = parse_experience_years(extract_experience(description))
    return parsed if parsed is not None else (-1, -1)


def _backfill_experience_columns(conn: sqlite3.Connection) -> None:
    """Populate exp_* for pre-migration rows (exp_min_years IS NULL) in batches of 500."""
    while True:
        rows = conn.execute(
            """
            SELECT id, experience, description FROM jobs
            WHERE exp_min_years IS NULL
            ORDER BY id
            LIMIT 500
            """
        ).fetchall()
        if not rows:
            return
        conn.executemany(
            "UPDATE jobs SET exp_min_years = ?, exp_max_years = ? WHERE id = ?",
            [(*_experience_years(row["experience"], row["description"]), row["id"]) for row in rows],
        )
        conn.commit()


def init_db() -> None:
    """Create schema, indexes, and FTS5 index, then seed sources if empty."""
    conn = get_conn()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                platform TEXT NOT NULL,
                slug TEXT NOT NULL,
                name TEXT NOT NULL,
                board_url TEXT NOT NULL,
                priority INTEGER NOT NULL DEFAULT 0,
                enabled INTEGER NOT NULL DEFAULT 1,
                etag TEXT,
                last_modified TEXT,
                last_status TEXT DEFAULT 'pending',
                last_error TEXT,
                last_fetched_at TEXT,
                next_fetch_at TEXT,
                job_count INTEGER NOT NULL DEFAULT 0,
                fail_streak INTEGER NOT NULL DEFAULT 0,
                UNIQUE(platform, slug)
            );

            CREATE INDEX IF NOT EXISTS idx_sources_due
                ON sources(enabled, priority DESC, next_fetch_at ASC);
            CREATE INDEX IF NOT EXISTS idx_sources_platform
                ON sources(platform, enabled);
            CREATE INDEX IF NOT EXISTS idx_sources_fetched
                ON sources(last_fetched_at) WHERE last_fetched_at IS NOT NULL;

            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                source_id INTEGER REFERENCES sources(id) ON DELETE CASCADE,
                platform TEXT NOT NULL,
                company TEXT NOT NULL,
                title TEXT NOT NULL,
                location TEXT NOT NULL DEFAULT '',
                work_mode TEXT NOT NULL DEFAULT 'Unspecified',
                job_type TEXT NOT NULL DEFAULT '',
                department TEXT NOT NULL DEFAULT '',
                salary TEXT NOT NULL DEFAULT '',
                experience TEXT NOT NULL DEFAULT '',
                exp_min_years INTEGER,
                exp_max_years INTEGER,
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

            CREATE INDEX IF NOT EXISTS idx_jobs_active_posted
                ON jobs(is_active, posted_at DESC, fetched_at DESC);
            CREATE INDEX IF NOT EXISTS idx_jobs_platform
                ON jobs(platform, is_active);
            CREATE INDEX IF NOT EXISTS idx_jobs_active_platform
                ON jobs(is_active, platform);
            CREATE INDEX IF NOT EXISTS idx_jobs_work_mode
                ON jobs(work_mode, is_active);
            CREATE INDEX IF NOT EXISTS idx_jobs_hr_email
                ON jobs(has_hr_email, is_active);
            CREATE INDEX IF NOT EXISTS idx_jobs_source_id
                ON jobs(source_id);
            CREATE INDEX IF NOT EXISTS idx_jobs_fetched
                ON jobs(is_active, fetched_at);
            CREATE INDEX IF NOT EXISTS idx_jobs_active_posted_fetched
                ON jobs(is_active, posted_at DESC, fetched_at DESC, id ASC);

            CREATE TABLE IF NOT EXISTS saved_jobs (
                job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS jobs_fts USING fts5(
                job_id UNINDEXED,
                title,
                company,
                location,
                department,
                skills_text,
                description,
                tokenize='porter unicode61'
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS jobs_meta_fts USING fts5(
                job_id UNINDEXED,
                title,
                company,
                location,
                department,
                skills_text,
                tokenize='porter unicode61',
                prefix='2 3'
            );

            CREATE TABLE IF NOT EXISTS resumes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT NOT NULL,
                raw_text TEXT NOT NULL,
                parsed_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS tailored_cvs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                resume_id INTEGER NOT NULL,
                job_id TEXT NOT NULL,
                tailored_json TEXT NOT NULL,
                changes_json TEXT NOT NULL DEFAULT '[]',
                covered_keywords_json TEXT NOT NULL DEFAULT '[]',
                missing_keywords_json TEXT NOT NULL DEFAULT '[]',
                cover_letter TEXT NOT NULL DEFAULT '',
                hr_email_subject TEXT NOT NULL DEFAULT '',
                hr_email_body TEXT NOT NULL DEFAULT '',
                provider_used TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE(resume_id, job_id)
            );

            CREATE TABLE IF NOT EXISTS sync_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mode TEXT NOT NULL,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                sources_checked INTEGER NOT NULL DEFAULT 0,
                sources_not_modified INTEGER NOT NULL DEFAULT 0,
                jobs_upserted INTEGER NOT NULL DEFAULT 0,
                errors INTEGER NOT NULL DEFAULT 0,
                duration_ms INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        conn.commit()
        _ensure_column(conn, "jobs", "exp_min_years", "INTEGER")
        _ensure_column(conn, "jobs", "exp_max_years", "INTEGER")
        _ensure_column(conn, "jobs", "detail_checked_at", "TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_exp ON jobs(exp_min_years, exp_max_years)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_jobs_enrich_pending ON jobs(is_active, detail_checked_at, posted_at DESC) "
            "WHERE is_active = 1 AND description = '' AND detail_checked_at IS NULL"
        )
        _backfill_experience_columns(conn)
        if conn.execute("SELECT 1 FROM jobs WHERE is_active = 1 LIMIT 1").fetchone() and not conn.execute("SELECT 1 FROM jobs_meta_fts LIMIT 1").fetchone():
            conn.execute(
                """
                INSERT INTO jobs_meta_fts (job_id, title, company, location, department, skills_text)
                SELECT id, title, company, location, department, COALESCE(skills_json, '')
                FROM jobs WHERE is_active = 1
                """
            )
        conn.execute("PRAGMA user_version = 1")
        conn.commit()
        seed_sources(conn)
        # Ensure newly added bulk portals (e.g., Indian portals) are present in
        # existing databases without disturbing already-synced boards.
        now = utc_iso()
        conn.executemany(
            """
            INSERT OR IGNORE INTO sources
                (platform, slug, name, board_url, priority, enabled, last_status, next_fetch_at)
            VALUES (?, ?, ?, ?, ?, 1, 'pending', ?)
            """,
            [(p, s, n, u, pr, now) for p, s, n, u, pr in BULK_PORTAL_SOURCES],
        )
        # Enable platforms that gained a connector after the database was first
        # seeded. Only never-fetched rows are touched so that manually disabled,
        # erroring, and gone boards keep their current state.
        placeholders = ", ".join("?" for _ in FAST_ATS_PLATFORMS)
        conn.execute(
            f"""
            UPDATE sources SET enabled = 1
            WHERE enabled = 0 AND last_status = 'pending'
              AND platform IN ({placeholders})
            """,
            FAST_ATS_PLATFORMS,
        )
        conn.commit()
        # Multi-user tables live in their own module so the base schema stays
        # readable. Imported lazily to keep module import order flexible.
        from accounts import ensure_schema as ensure_account_schema

        ensure_account_schema(conn)
    finally:
        conn.close()


def _format_board_url(platform: str, slug: str) -> str:
    if platform == "greenhouse":
        return f"https://boards.greenhouse.io/{slug}"
    if platform == "lever":
        return f"https://jobs.lever.co/{slug}"
    if platform == "ashby":
        return f"https://jobs.ashbyhq.com/{slug}"
    if platform == "workable":
        return f"https://apply.workable.com/{slug}"
    if platform == "recruitee":
        return f"https://{slug}.recruitee.com" if "." not in slug else f"https://{slug}"
    if platform == "pinpoint":
        return f"https://{slug}.pinpointhq.com"
    if platform == "bamboohr":
        return f"https://{slug}.bamboohr.com/careers"
    if platform == "breezy":
        return f"https://{slug}.breezy.hr"
    if platform == "smartrecruiters":
        return f"https://careers.smartrecruiters.com/{slug}"
    if platform == "personio":
        return f"https://{slug}.jobs.personio.de" if "." not in slug else f"https://{slug}"
    if platform in ("workday", "teamtailor"):
        return f"https://{slug}" if "." in slug else f"https://{slug}.{platform}.com"
    if platform == "eightfold":
        return f"https://{slug}.eightfold.ai"
    if platform in ("jibe", "oraclecloud", "softgarden", "phenom", "dark"):
        # These platforms are only reachable at a real domain. A short slug
        # without a dot cannot form a valid board URL, so return it as-is and
        # let the source be marked gone rather than building https://<slug>.
        return f"https://{slug}" if "." in slug else slug
    if platform == "jazzhr":
        return f"https://{slug}.applytojob.com/apply/jobs"
    if platform == "jobvite":
        return f"https://jobs.jobvite.com/{slug}/jobs"
    if platform == "jobscore":
        return f"https://careers.jobscore.com/careers/{slug}"
    if platform == "icims":
        return f"https://{slug}.icims.com/jobs/search?ss=1" if "." not in slug else f"https://{slug}/jobs/search?ss=1"
    if platform == "successfactors":
        return f"https://{slug}/search/?q=" if "." in slug else f"https://{slug}"
    if platform == "join":
        return f"https://join.com/companies/{slug}"
    if platform == "recruiterbox":
        return f"https://{slug}.recruiterbox.com/jobs" if "." not in slug else f"https://{slug}/jobs"
    if platform == "paylocity":
        return f"https://recruiting.paylocity.com/Recruiting/Jobs/All/{slug}"
    if platform == "paycom":
        return f"https://www.paycomonline.net/v4/ats/web.php/jobs?clientkey={slug}"
    if platform == "ukg":
        parts = slug.split(":")
        if len(parts) == 3:
            host, tenant, guid = parts
            return f"https://{host}/{tenant}/JobBoard/{guid}"
        return f"https://{slug}" if "." in slug else slug
    if platform == "dayforce":
        return f"https://{slug}.dayforcehcm.com/CandidatePortal" if "." not in slug else f"https://{slug}/CandidatePortal"
    if platform == "governmentjobs":
        return f"https://www.governmentjobs.com/careers/{slug}"
    if platform == "cornerstone":
        return f"https://{slug}.csod.com/" if "." not in slug else f"https://{slug}/"
    if platform == "crelate":
        return f"https://{slug}.crelate.com/portal/default" if "." not in slug else f"https://{slug}/portal/default"
    if platform == "gohire":
        return f"https://{slug}.gohire.io/jobs" if "." not in slug else f"https://{slug}/jobs"
    if platform == "comeet":
        return f"https://www.comeet.co/careers/{slug}"
    if platform == "taleo":
        return f"https://{slug}.taleo.net/careersection/" if "." not in slug else f"https://{slug}"
    if platform == "usajobs":
        return f"https://www.usajobs.gov/Search/Results?hiringAgency={slug}"
    return slug if slug.startswith("http") else f"https://{slug}"


def _clean_company_name(slug: str) -> str:
    base = slug.split(".")[0].replace("-", " ").replace("_", " ").strip()
    return base.title() if base else slug


def seed_sources(conn: sqlite3.Connection) -> int:
    """Seed bulk job portals and CC0 ATS career-board slugs on initial startup."""
    existing = conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
    if existing > 0:
        return 0

    now = utc_iso()
    rows: list[tuple[Any, ...]] = []
    for platform, slug, name, url, prio in BULK_PORTAL_SOURCES:
        rows.append((platform, slug, name, url, prio, 1, "pending", now))

    if SLUGS_PATH.exists():
        data = json.loads(SLUGS_PATH.read_text(encoding="utf-8"))
        ats_map: dict[str, list[str]] = data.get("ats", {})
        # Assign higher initial priority to fast single-request JSON ATS platforms
        prio_map = {
            "greenhouse": 40,
            "lever": 40,
            "ashby": 40,
            "workable": 35,
            "recruitee": 30,
            "pinpoint": 30,
            "breezy": 25,
            "smartrecruiters": 25,
            "personio": 20,
            "bamboohr": 20,
            "teamtailor": 15,
            "workday": 15,
            "eightfold": 30,
            "jibe": 30,
            "oraclecloud": 25,
            "softgarden": 20,
            "jazzhr": 25,
            "jobvite": 20,
            "jobscore": 20,
            "icims": 25,
            "successfactors": 20,
        }
        for platform, slugs in ats_map.items():
            if not isinstance(slugs, list):
                continue
            prio = prio_map.get(platform, 5)
            enabled = 1 if platform in FAST_ATS_PLATFORMS else 0
            for slug in slugs:
                if not slug or not isinstance(slug, str):
                    continue
                rows.append(
                    (
                        platform,
                        slug,
                        _clean_company_name(slug),
                        _format_board_url(platform, slug),
                        prio,
                        enabled,
                        "pending",
                        now,
                    )
                )

    conn.executemany(
        """
        INSERT OR IGNORE INTO sources
            (platform, slug, name, board_url, priority, enabled, last_status, next_fetch_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    conn.commit()
    return len(rows)


def bulk_upsert_jobs(conn: sqlite3.Connection, source_id: int, jobs: list[dict[str, Any]]) -> tuple[int, int]:
    """Upsert jobs in a single transaction, skipping FTS rewrites when content_hash is unchanged.

    Returns (total_seen, new_or_updated_count).
    """
    if not jobs:
        return 0, 0

    jobs_by_id = {job["id"]: job for job in jobs}
    ids = list(jobs_by_id)
    existing: dict[str, sqlite3.Row] = {}
    # Chunk IN-clause to stay well below SQLite parameter limits
    for start in range(0, len(ids), 400):
        chunk = ids[start : start + 400]
        placeholders = ",".join("?" for _ in chunk)
        for row in conn.execute(
            f"SELECT id, title, company, location, work_mode, job_type, department, "
            f"salary, experience, hr_emails, skills_json, description, content_hash, "
            f"posted_at, is_active FROM jobs WHERE id IN ({placeholders})", chunk
        ):
            existing[row["id"]] = row

    now = utc_iso()
    upsert_rows: list[tuple[Any, ...]] = []
    fts_changed_ids: list[str] = []
    fts_rows: list[tuple[Any, ...]] = []

    changed = 0
    for j in jobs_by_id.values():
        jid = j["id"]
        chash = j["content_hash"]
        hr_emails = j.get("hr_emails") or []
        skills = j.get("skills") or []
        location = j.get("location", "") or ""
        work_mode = j.get("work_mode", "Unspecified") or "Unspecified"
        job_type = j.get("job_type", "") or ""
        department = j.get("department", "") or ""
        salary = j.get("salary", "") or ""
        posted_at = j.get("posted_at")
        experience = j.get("experience", "") or ""
        description = j.get("description", "") or ""
        previous = existing.get(jid)
        # Preserve already-enriched details when a list-only board re-syncs
        # with an empty description so background/on-demand enrichment sticks.
        if previous is not None and not description and (previous["description"] or "").strip():
            description = previous["description"]
            location = location or (previous["location"] or "")
            if work_mode == "Unspecified" and previous["work_mode"]:
                work_mode = previous["work_mode"]
            job_type = job_type or (previous["job_type"] or "")
            department = department or (previous["department"] or "")
            salary = salary or (previous["salary"] or "")
            experience = experience or (previous["experience"] or "")
            if not hr_emails and previous["hr_emails"]:
                try:
                    hr_emails = json.loads(previous["hr_emails"])
                except ValueError:
                    hr_emails = []
            if not skills and previous["skills_json"]:
                try:
                    skills = json.loads(previous["skills_json"])
                except ValueError:
                    skills = []
            if previous["title"] == j["title"] and previous["company"] == j["company"]:
                chash = previous["content_hash"]
        posted_at = posted_at or (previous["posted_at"] if previous else "") or now
        skills_json = json.dumps(skills)
        exp_min_years, exp_max_years = _experience_years(experience, description)
        reindex = (
            previous is None
            or previous["content_hash"] != chash
            or previous["department"] != department
            or previous["skills_json"] != skills_json
            # A job deactivated by cleanup_stale_jobs/close_missing_jobs had its
            # FTS rows deleted; reactivating it must rebuild them or it becomes
            # permanently unsearchable even though its content is unchanged.
            or not previous["is_active"]
        )
        if reindex or not previous["is_active"]:
            changed += 1
        upsert_rows.append(
            (
                jid,
                source_id,
                j["platform"],
                j["company"],
                j["title"],
                location,
                work_mode,
                job_type,
                department,
                salary,
                experience,
                exp_min_years,
                exp_max_years,
                j["apply_url"],
                j.get("source_url", ""),
                json.dumps(hr_emails),
                1 if hr_emails else 0,
                skills_json,
                description,
                chash,
                posted_at,
                now,
            )
        )
        if reindex:
            fts_changed_ids.append(jid)
            fts_rows.append(
                (
                    jid,
                    j["title"],
                    j["company"],
                    location,
                    department,
                    " ".join(skills),
                    description,
                )
            )

    # Skip the row rewrite entirely when nothing actually changed. Without this
    # WHERE clause every sync rewrites every job and bumps fetched_at, which
    # defeats the content-hash skip and makes old jobs look newly fetched to
    # saved-search notifications. fetched_at only advances on a real change
    # (or reactivation).
    _changed = " OR ".join(
        f"jobs.{col} <> excluded.{col}"
        for col in (
            "company", "title", "location", "work_mode", "job_type", "department",
            "salary", "experience", "exp_min_years", "exp_max_years", "apply_url", "source_url", "hr_emails",
            "has_hr_email", "skills_json", "description", "content_hash", "posted_at",
        )
    )
    conn.executemany(
        f"""
        INSERT INTO jobs (
            id, source_id, platform, company, title, location, work_mode,
            job_type, department, salary, experience, exp_min_years, exp_max_years,
            apply_url, source_url,
            hr_emails, has_hr_email, skills_json, description, content_hash,
            posted_at, fetched_at, is_active
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
        ON CONFLICT(id) DO UPDATE SET
            company = excluded.company,
            title = excluded.title,
            location = excluded.location,
            work_mode = excluded.work_mode,
            job_type = excluded.job_type,
            department = excluded.department,
            salary = excluded.salary,
            experience = excluded.experience,
            exp_min_years = excluded.exp_min_years,
            exp_max_years = excluded.exp_max_years,
            apply_url = excluded.apply_url,
            source_url = excluded.source_url,
            hr_emails = excluded.hr_emails,
            has_hr_email = excluded.has_hr_email,
            skills_json = excluded.skills_json,
            description = excluded.description,
            content_hash = excluded.content_hash,
            posted_at = excluded.posted_at,
            fetched_at = CASE WHEN {_changed} OR jobs.is_active = 0
                              THEN excluded.fetched_at ELSE jobs.fetched_at END,
            is_active = 1
        WHERE {_changed} OR jobs.is_active = 0
        """,
        upsert_rows,
    )

    if fts_changed_ids:
        for start in range(0, len(fts_changed_ids), 400):
            chunk = fts_changed_ids[start : start + 400]
            placeholders = ",".join("?" for _ in chunk)
            conn.execute(f"DELETE FROM jobs_fts WHERE job_id IN ({placeholders})", chunk)
            conn.execute(f"DELETE FROM jobs_meta_fts WHERE job_id IN ({placeholders})", chunk)
        conn.executemany(
            """
            INSERT INTO jobs_fts (job_id, title, company, location, department, skills_text, description)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            fts_rows,
        )
        conn.executemany(
            """
            INSERT INTO jobs_meta_fts (job_id, title, company, location, department, skills_text)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [row[:6] for row in fts_rows],
        )

    return len(jobs_by_id), changed


def close_missing_jobs(conn: sqlite3.Connection, source_id: int, active_ids: set[str]) -> int:
    """Mark jobs absent from a complete source snapshot as closed.

    Also drops their FTS rows (in 400-id chunks to stay under SQLite's
    parameter limit); bulk_upsert_jobs rebuilds FTS if a job is reactivated.
    """
    missing_ids = [
        row["id"]
        for row in conn.execute(
            "SELECT id FROM jobs WHERE source_id = ? AND is_active = 1", (source_id,)
        )
        if row["id"] not in active_ids
    ]
    if not missing_ids:
        return 0
    for start in range(0, len(missing_ids), 400):
        chunk = missing_ids[start : start + 400]
        placeholders = ",".join("?" for _ in chunk)
        conn.execute(f"UPDATE jobs SET is_active = 0 WHERE id IN ({placeholders})", chunk)
        conn.execute(f"DELETE FROM jobs_fts WHERE job_id IN ({placeholders})", chunk)
        conn.execute(f"DELETE FROM jobs_meta_fts WHERE job_id IN ({placeholders})", chunk)
    return len(missing_ids)


def update_source_after_fetch(
    conn: sqlite3.Connection,
    source_id: int,
    status: str,
    job_count: int | None = None,
    etag: str | None = None,
    last_modified: str | None = None,
    error: str | None = None,
    current_fail_streak: int = 0,
) -> None:
    """Update source caching headers and compute adaptive next_fetch_at."""
    now = utc_now()
    now_str = utc_iso(now)

    if status == "gone":
        conn.execute(
            """
            UPDATE sources
            SET enabled = 0, last_status = 'gone', last_error = ?, last_fetched_at = ?,
                job_count = COALESCE(?, job_count), etag = NULL, last_modified = NULL
            WHERE id = ?
            """,
            (error or "HTTP 404/410", now_str, job_count, source_id),
        )
        return

    if status == "error":
        streak = current_fail_streak + 1
        backoff_hours = min(168, 2 ** min(streak, 7))
        next_at = utc_iso(now + timedelta(hours=backoff_hours))
        conn.execute(
            """
            UPDATE sources
            SET last_status = 'error', last_error = ?, last_fetched_at = ?,
                next_fetch_at = ?, fail_streak = ?
            WHERE id = ?
            """,
            ((error or "")[:300], now_str, next_at, streak, source_id),
        )
        return

    # Live bulk portals refresh every 5 minutes (ETag/304 makes this cheap);
    # active ATS boards refresh every 15 minutes; quiet boards wait 48 hours.
    plat_row = conn.execute("SELECT platform FROM sources WHERE id = ?", (source_id,)).fetchone()
    plat = plat_row["platform"] if plat_row else ""
    if plat in BULK_LIVE_PLATFORMS:
        next_at = utc_iso(now + timedelta(minutes=5))
    elif (job_count or 0) > 0:
        next_at = utc_iso(now + timedelta(minutes=15))
    else:
        next_at = utc_iso(now + timedelta(hours=48))
    if status == "not_modified":
        conn.execute(
            """
            UPDATE sources
            SET enabled = CASE WHEN last_status = 'gone' THEN 1 ELSE enabled END,
                last_status = 'ok_304', last_error = NULL, last_fetched_at = ?,
                next_fetch_at = ?, fail_streak = 0
            WHERE id = ?
            """,
            (now_str, next_at, source_id),
        )
        return

    conn.execute(
        """
        UPDATE sources
        SET enabled = CASE WHEN last_status = 'gone' THEN 1 ELSE enabled END,
            last_status = 'ok', last_error = NULL, last_fetched_at = ?,
            next_fetch_at = ?, job_count = COALESCE(?, job_count),
            etag = ?, last_modified = ?,
            fail_streak = 0
        WHERE id = ?
        """,
        (now_str, next_at, job_count, etag, last_modified, source_id),
    )


def get_due_sources(conn: sqlite3.Connection, limit: int = 120, include_bulk: bool = True) -> list[dict[str, Any]]:
    """Fetch a diverse, fast-sync batch across bulk portals, custom boards, and major ATS platforms."""
    now = utc_iso()
    rows: list[sqlite3.Row] = []
    seen_ids: set[int] = set()

    if include_bulk:
        for r in conn.execute(
            """
            SELECT * FROM sources
            WHERE enabled = 1 AND priority >= 80 AND platform != 'manual'
              AND (next_fetch_at IS NULL OR next_fetch_at <= ?)
            ORDER BY priority DESC, COALESCE(last_fetched_at, '') ASC, id ASC
            LIMIT ?
            """,
            (now, min(20, limit)),
        ).fetchall():
            rows.append(r)
            seen_ids.add(r["id"])

    # Spread remaining slots evenly across verified single-request ATS platforms
    remaining = limit - len(rows)
    spread_platforms = tuple(p for p in FAST_ATS_PLATFORMS if p != "dark")
    per_platform = max(2, remaining // max(1, len(spread_platforms)))
    for plat in spread_platforms:
        if len(rows) >= limit:
            break
        plat_rows = conn.execute(
            """
            SELECT * FROM sources
            WHERE enabled = 1 AND platform = ? AND priority < 80
              AND (next_fetch_at IS NULL OR next_fetch_at <= ?)
            ORDER BY
                CASE WHEN last_fetched_at IS NULL THEN 0 ELSE 1 END ASC,
                next_fetch_at ASC, id ASC
            LIMIT ?
            """,
            (plat, now, min(per_platform, limit - len(rows))),
        ).fetchall()
        for r in plat_rows:
            if r["id"] not in seen_ids:
                rows.append(r)
                seen_ids.add(r["id"])

    if len(rows) < limit:
        extra_rows = conn.execute(
            """
            SELECT * FROM sources
            WHERE enabled = 1 AND platform != 'manual'
              AND (? OR priority < 80)
              AND (next_fetch_at IS NULL OR next_fetch_at <= ?)
            ORDER BY priority DESC, next_fetch_at ASC, id ASC
            LIMIT ?
            """,
            (include_bulk, now, limit),
        ).fetchall()
        for r in extra_rows:
            if r["id"] not in seen_ids:
                rows.append(r)
                seen_ids.add(r["id"])
                if len(rows) >= limit:
                    break

    return [dict(r) for r in rows]


def apply_enriched_job(
    conn: sqlite3.Connection,
    job_id: str,
    enriched: dict[str, Any],
    *,
    checked_at: str | None = None,
) -> None:
    """Persist an enriched job payload and refresh its FTS5 indexes (caller commits)."""
    hr_emails = enriched.get("hr_emails") or []
    skills = enriched.get("skills") or []
    exp_min_years, exp_max_years = _experience_years(
        enriched.get("experience"), enriched.get("description") or ""
    )
    now = checked_at or utc_iso()
    conn.execute(
        """
        UPDATE jobs
        SET title = ?, company = ?, location = ?, work_mode = ?, job_type = ?,
            department = ?, salary = ?, experience = ?, hr_emails = ?,
            has_hr_email = ?, skills_json = ?, description = ?, content_hash = ?,
            exp_min_years = ?, exp_max_years = ?, detail_checked_at = ?
        WHERE id = ?
        """,
        (
            enriched["title"],
            enriched["company"],
            enriched["location"],
            enriched["work_mode"],
            enriched["job_type"],
            enriched["department"],
            enriched["salary"],
            enriched["experience"],
            json.dumps(hr_emails),
            1 if hr_emails else 0,
            json.dumps(skills),
            enriched["description"],
            enriched["content_hash"],
            exp_min_years,
            exp_max_years,
            now,
            job_id,
        ),
    )
    conn.execute("DELETE FROM jobs_fts WHERE job_id = ?", (job_id,))
    conn.execute("DELETE FROM jobs_meta_fts WHERE job_id = ?", (job_id,))
    skills_text = " ".join(skills)
    conn.execute(
        """
        INSERT INTO jobs_fts (job_id, title, company, location, department, skills_text, description)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            job_id,
            enriched["title"],
            enriched["company"],
            enriched["location"],
            enriched["department"],
            skills_text,
            enriched["description"],
        ),
    )
    conn.execute(
        """
        INSERT INTO jobs_meta_fts (job_id, title, company, location, department, skills_text)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            job_id,
            enriched["title"],
            enriched["company"],
            enriched["location"],
            enriched["department"],
            skills_text,
        ),
    )


def mark_detail_checked(
    conn: sqlite3.Connection, job_ids: list[str], *, checked_at: str | None = None
) -> None:
    """Stamp detail_checked_at on jobs whose detail page lacked a description."""
    if not job_ids:
        return
    now = checked_at or utc_iso()
    for start in range(0, len(job_ids), 400):
        chunk = job_ids[start : start + 400]
        placeholders = ",".join("?" for _ in chunk)
        conn.execute(
            f"UPDATE jobs SET detail_checked_at = ? WHERE id IN ({placeholders})",
            [now, *chunk],
        )
