"""Shared pytest fixtures that isolate every test from the live database."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db  # noqa: E402


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    """Point db at a throwaway database and seed only the bulk portals.

    The real ``data/jobhunter.db`` is never opened, and ``slugs.json`` is
    deliberately absent so seeding stays fast.
    """
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(db, "DATA_DIR", data_dir)
    monkeypatch.setattr(db, "DB_PATH", data_dir / "jobhunter.db")
    monkeypatch.setattr(db, "SLUGS_PATH", data_dir / "slugs.json")
    db.init_db()
    yield db


@pytest.fixture
def client(isolated_db, monkeypatch):
    """FastAPI TestClient wired to the isolated database with no background sync."""
    import server

    async def _noop_scheduler():
        return None

    monkeypatch.setattr(server, "daily_scheduler_loop", _noop_scheduler)
    monkeypatch.setattr(server, "_load_env_sources", lambda: None)
    for var in ("JH_ADMIN_USERNAME", "JH_ADMIN_PASSWORD", "JH_ADMIN_NAME"):
        monkeypatch.delenv(var, raising=False)
    from fastapi.testclient import TestClient

    with TestClient(server.app) as test_client:
        yield test_client
