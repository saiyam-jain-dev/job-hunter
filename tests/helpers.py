"""Small helpers shared by the isolated test suite."""


def insert_source(conn, platform="greenhouse", slug="acme", name="Acme", priority=10, enabled=1):
    """Insert a source row and return its id."""
    cur = conn.execute(
        """
        INSERT INTO sources (platform, slug, name, board_url, priority, enabled, last_status)
        VALUES (?, ?, ?, ?, ?, ?, 'pending')
        """,
        (platform, slug, name, f"https://{slug}.example.com", priority, enabled),
    )
    return cur.lastrowid


from datetime import datetime, timedelta, timezone


def _recent_posted_at(days_ago: int = 1) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def make_job(job_id, **overrides):
    """Build a complete job dict accepted by db.bulk_upsert_jobs."""
    job = {
        "id": job_id,
        "platform": "test",
        "company": "Acme",
        "title": "Software Engineer",
        "location": "Remote",
        "work_mode": "Remote",
        "job_type": "Full-time",
        "department": "Engineering",
        "salary": "$100k",
        "experience": "3-5 years",
        "apply_url": "https://acme.example.com/apply",
        "source_url": "https://acme.example.com",
        "hr_emails": ["hr@acme.example.com"],
        "skills": ["Python"],
        "description": "Build Python services.",
        "content_hash": f"hash-{job_id}",
        "posted_at": _recent_posted_at(),
    }
    job.update(overrides)
    return job
