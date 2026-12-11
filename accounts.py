"""Multi-user accounts, saved searches, notifications, and applications.

This module is deliberately independent of ``db`` so it can be imported by the
storage layer without creating an import cycle. Every function takes an open
``sqlite3.Connection`` and commits when it mutates state.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
from datetime import datetime, timezone
from typing import Any

PBKDF2_ITERATIONS = 200_000
_EMAIL_RE = re.compile(r"^[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+$")
APPLICATION_STATUSES = ("prepared", "applied", "interview", "offer", "rejected", "withdrawn")


def utc_iso(dt: datetime | None = None) -> str:
    return (dt or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── Password hashing ─────────────────────────────────────────────────────────


def hash_password(password: str) -> str:
    if not password or len(password) < 8:
        raise ValueError("Password must be at least 8 characters")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, iterations_text, salt_hex, digest_hex = stored.split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        iterations = int(iterations_text)
        # A tampered iterations field must not turn login into a CPU DoS.
        if not 1 <= iterations <= 2_000_000:
            return False
        expected = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), iterations
        )
        return hmac.compare_digest(expected.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


_DUMMY_HASH: str | None = None


def _dummy_hash() -> str:
    """Hash verified (and discarded) for unknown emails so login timing does
    not reveal whether an account exists."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password(secrets.token_urlsafe(24))
    return _DUMMY_HASH


def normalize_email(email: str) -> str:
    value = (email or "").strip().casefold()
    if not _EMAIL_RE.fullmatch(value):
        raise ValueError("Enter a valid email address")
    return value


def public_user(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    data = dict(row)
    return {
        "id": data["id"],
        "email": data["email"],
        "name": data.get("name") or "",
        "created_at": data.get("created_at"),
        "is_admin": bool(data.get("is_admin") or 0),
    }


# ── Schema ───────────────────────────────────────────────────────────────────


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL,
    is_admin INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_saved_jobs (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, job_id)
);

CREATE TABLE IF NOT EXISTS saved_searches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL DEFAULT '',
    query TEXT NOT NULL DEFAULT '',
    platform TEXT NOT NULL DEFAULT '',
    work_mode TEXT NOT NULL DEFAULT '',
    has_hr INTEGER NOT NULL DEFAULT 0,
    last_checked_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_saved_searches_user ON saved_searches(user_id);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL DEFAULT 'search',
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    job_id TEXT,
    search_id INTEGER,
    read_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, read_at);

CREATE TABLE IF NOT EXISTS notified_jobs (
    search_id INTEGER NOT NULL REFERENCES saved_searches(id) ON DELETE CASCADE,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    notified_at TEXT NOT NULL,
    PRIMARY KEY (search_id, job_id)
);
CREATE INDEX IF NOT EXISTS idx_notified_jobs_search ON notified_jobs(search_id);

CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    job_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'prepared',
    notes TEXT NOT NULL DEFAULT '',
    resume_id INTEGER,
    applied_at TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, job_id)
);
CREATE INDEX IF NOT EXISTS idx_applications_user ON applications(user_id, status);
"""


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, decl: str) -> None:
    columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Create account tables and add the per-user resume column to old databases."""
    conn.executescript(SCHEMA_SQL)
    _ensure_column(conn, "resumes", "user_id", "INTEGER")
    _ensure_column(conn, "users", "is_admin", "INTEGER NOT NULL DEFAULT 0")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_resumes_user ON resumes(user_id, id DESC)")
    # Existing single-user installs predate is_admin: promote the earliest
    # account so the owner keeps access to admin endpoints. Idempotent.
    conn.execute(
        """
        UPDATE users SET is_admin = 1
        WHERE id = (SELECT MIN(id) FROM users)
          AND NOT EXISTS (SELECT 1 FROM users WHERE is_admin = 1)
        """
    )
    conn.commit()


# ── Users ────────────────────────────────────────────────────────────────────


def create_user(conn: sqlite3.Connection, email: str, password: str, name: str = "") -> dict[str, Any]:
    email = normalize_email(email)
    if conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
        raise ValueError("An account with that email already exists")
    # When JH_ADMIN_USERNAME is configured, only that account is admin;
    # otherwise the first account on a fresh install becomes admin.
    configured_admin = os.environ.get("JH_ADMIN_USERNAME", "").strip()
    if configured_admin:
        is_first_admin = 0
    else:
        is_first_admin = 0 if conn.execute("SELECT 1 FROM users WHERE is_admin = 1").fetchone() else 1
    try:
        cur = conn.execute(
            "INSERT INTO users (email, name, password_hash, is_admin, created_at) VALUES (?, ?, ?, ?, ?)",
            (email, (name or "").strip()[:120], hash_password(password), is_first_admin, utc_iso()),
        )
    except sqlite3.IntegrityError:
        # Race: two concurrent signups with the same email. The UNIQUE(email)
        # constraint is the source of truth; report a clean 400 instead of a 500.
        raise ValueError("An account with that email already exists")
    conn.commit()
    row = conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
    return public_user(row)


def ensure_admin_account(
    conn: sqlite3.Connection, username: str, password: str, name: str = "Admin"
) -> dict[str, Any] | None:
    """Create or update the env-configured admin account (username or email)."""
    ident = (username or "").strip().casefold()
    if not ident or not password:
        return None
    pw_hash = hash_password(password)
    row = conn.execute("SELECT * FROM users WHERE email = ?", (ident,)).fetchone()
    if row:
        needs_pw = not verify_password(password, row["password_hash"])
        if not row["is_admin"] or needs_pw:
            conn.execute(
                "UPDATE users SET is_admin = 1, password_hash = ? WHERE id = ?",
                (pw_hash if needs_pw else row["password_hash"], row["id"]),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone()
        return public_user(row)
    cur = conn.execute(
        "INSERT INTO users (email, name, password_hash, is_admin, created_at) VALUES (?, ?, ?, 1, ?)",
        (ident, (name or "Admin").strip()[:120], pw_hash, utc_iso()),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
    return public_user(row)


def authenticate(conn: sqlite3.Connection, email: str, password: str) -> dict[str, Any] | None:
    ident = (email or "").strip().casefold()
    if not ident or any(ch.isspace() for ch in ident):
        verify_password(password, _dummy_hash())
        return None
    row = conn.execute("SELECT * FROM users WHERE email = ?", (ident,)).fetchone()
    if not row:
        # Spend the same PBKDF2 time as a real check; otherwise response
        # timing reveals which emails are registered.
        verify_password(password, _dummy_hash())
        return None
    if not verify_password(password, row["password_hash"]):
        return None
    return public_user(row)


# ── Saved searches and notifications ─────────────────────────────────────────


def add_saved_search(conn: sqlite3.Connection, user_id: int, **fields: Any) -> dict[str, Any]:
    now = utc_iso()
    cur = conn.execute(
        """
        INSERT INTO saved_searches
            (user_id, name, query, platform, work_mode, has_hr, last_checked_at, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            str(fields.get("name") or "")[:120],
            str(fields.get("query") or "")[:200],
            str(fields.get("platform") or "")[:60],
            str(fields.get("work_mode") or "")[:30],
            1 if fields.get("has_hr") else 0,
            now,
            now,
        ),
    )
    conn.commit()
    return dict(conn.execute("SELECT * FROM saved_searches WHERE id = ?", (cur.lastrowid,)).fetchone())


def list_saved_searches(conn: sqlite3.Connection, user_id: int) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in conn.execute(
            "SELECT * FROM saved_searches WHERE user_id = ? ORDER BY id DESC", (user_id,)
        )
    ]


def delete_saved_search(conn: sqlite3.Connection, user_id: int, search_id: int) -> bool:
    cur = conn.execute(
        "DELETE FROM saved_searches WHERE id = ? AND user_id = ?", (search_id, user_id)
    )
    conn.commit()
    return bool(cur.rowcount)


def refresh_notifications(conn: sqlite3.Connection, user_id: int) -> None:
    """Turn new matches for saved searches into notifications (lazy, on read).

    Each (search, job) pair is notified at most once via ``notified_jobs`` so a
    quiet re-check never re-notifies the same match, and jobs fetched in the
    same second as the last check are not silently skipped.
    """
    searches = conn.execute("SELECT * FROM saved_searches WHERE user_id = ?", (user_id,)).fetchall()
    if not searches:
        return
    now = utc_iso()
    for search in searches:
        since = search["last_checked_at"] or search["created_at"]
        where = ["j.is_active = 1", "j.fetched_at >= ?"]
        params: list[Any] = [since]
        if search["query"]:
            # Escape LIKE wildcards so a saved query containing % or _ matches
            # literally instead of acting as a wildcard.
            literal = (
                search["query"].strip().replace("!", "!!").replace("%", "!%").replace("_", "!_")
            )
            like = f"%{literal}%"
            where.append(
                "(j.title LIKE ? ESCAPE '!' OR j.description LIKE ? ESCAPE '!' "
                "OR j.skills_json LIKE ? ESCAPE '!')"
            )
            params.extend([like, like, like])
        if search["platform"]:
            where.append("j.platform = ?")
            params.append(search["platform"])
        if search["work_mode"]:
            where.append("j.work_mode = ?")
            params.append(search["work_mode"])
        if search["has_hr"]:
            where.append("j.has_hr_email = 1")
        # Exclude jobs already notified for this search so re-checks are idempotent.
        where.append("j.id NOT IN (SELECT job_id FROM notified_jobs WHERE search_id = ?)")
        params.append(search["id"])
        rows = conn.execute(
            f"SELECT j.id, j.fetched_at FROM jobs j WHERE {' AND '.join(where)}",
            params,
        ).fetchall()
        if rows:
            label = search["name"] or search["query"] or "your saved search"
            conn.execute(
                """
                INSERT INTO notifications (user_id, kind, title, body, search_id, created_at)
                VALUES (?, 'search', ?, '', ?, ?)
                """,
                (user_id, f"{len(rows)} new job{'s' if len(rows) != 1 else ''} for {label}", search["id"], now),
            )
            conn.executemany(
                "INSERT OR IGNORE INTO notified_jobs (search_id, job_id, notified_at) VALUES (?, ?, ?)",
                [(search["id"], job_id, fetched_at or now) for job_id, fetched_at in rows],
            )
        # Advance the watermark to the newest job we just accounted for. Using
        # wall-clock time alone would re-notify forever when a job's fetched_at
        # is ahead of this machine's clock, and a quiet sweep must never move
        # the watermark backwards.
        newest = max((fetched_at or since for _, fetched_at in rows), default=since)
        watermark = max(now, since, newest)
        conn.execute(
            "UPDATE saved_searches SET last_checked_at = ? WHERE id = ?",
            (watermark, search["id"]),
        )
    conn.commit()


def list_notifications(conn: sqlite3.Connection, user_id: int, limit: int = 50) -> dict[str, Any]:
    refresh_notifications(conn, user_id)
    rows = [
        dict(row)
        for row in conn.execute(
            "SELECT * FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        )
    ]
    unread = conn.execute(
        "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND read_at IS NULL", (user_id,)
    ).fetchone()[0]
    return {"items": rows, "unread": unread}


def mark_notifications_read(
    conn: sqlite3.Connection, user_id: int, ids: list[int] | None = None
) -> int:
    now = utc_iso()
    if ids:
        placeholders = ",".join("?" for _ in ids)
        cur = conn.execute(
            f"UPDATE notifications SET read_at = ? WHERE user_id = ? AND id IN ({placeholders}) AND read_at IS NULL",
            (now, user_id, *ids),
        )
    else:
        cur = conn.execute(
            "UPDATE notifications SET read_at = ? WHERE user_id = ? AND read_at IS NULL",
            (now, user_id),
        )
    conn.commit()
    return cur.rowcount


# ── Applications ─────────────────────────────────────────────────────────────


def upsert_application(
    conn: sqlite3.Connection,
    user_id: int,
    job_id: str,
    status: str = "prepared",
    notes: str | None = None,
    resume_id: int | None = None,
) -> dict[str, Any]:
    status = status if status in APPLICATION_STATUSES else "prepared"
    now = utc_iso()
    applied_at = now if status == "applied" else None
    conn.execute(
        """
        INSERT INTO applications (user_id, job_id, status, notes, resume_id, applied_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id, job_id) DO UPDATE SET
            status = excluded.status,
            notes = COALESCE(?, applications.notes),
            resume_id = COALESCE(?, applications.resume_id),
            applied_at = COALESCE(applications.applied_at, excluded.applied_at),
            updated_at = excluded.updated_at
        """,
        (
            user_id, job_id, status, notes or "", resume_id, applied_at, now,
            notes, resume_id,
        ),
    )
    conn.commit()
    return dict(
        conn.execute(
            "SELECT * FROM applications WHERE user_id = ? AND job_id = ?", (user_id, job_id)
        ).fetchone()
    )


def list_applications(conn: sqlite3.Connection, user_id: int) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in conn.execute(
            """
            SELECT a.*, j.title, j.company, j.apply_url, j.platform, j.location
            FROM applications a LEFT JOIN jobs j ON j.id = a.job_id
            WHERE a.user_id = ? ORDER BY a.updated_at DESC, a.id DESC
            """,
            (user_id,),
        )
    ]


def delete_application(conn: sqlite3.Connection, user_id: int, application_id: int) -> bool:
    cur = conn.execute(
        "DELETE FROM applications WHERE id = ? AND user_id = ?", (application_id, user_id)
    )
    conn.commit()
    return bool(cur.rowcount)
