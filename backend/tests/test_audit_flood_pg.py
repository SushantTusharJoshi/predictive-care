"""The bounded audit trail (app/data/audit_store.py) and the connection check on a real Postgres.

The upserts are what keep the counts right when requests arrive together, so they are run here concurrently
through a real connection pool, and once end to end through the API. Skipped unless PC_TEST_DATABASE_URL is set
(see tests/conftest.py).
"""
import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from starlette.testclient import TestClient

import app.data.audit_store as audit_store
import app.data.database_pg as db
from app.services import auth

pytestmark = pytest.mark.postgres

NOW = datetime(2026, 11, 28, 10, 15, 30, tzinfo=UTC)


@pytest.fixture()
def pooled(pg_db, monkeypatch):
    """The test database behind a real QueuePool (20 connections, no overflow), so concurrent requests contend
    for the same rows the way API requests do."""
    engine = create_async_engine(db._async_engine.url, pool_size=20, max_overflow=0)
    monkeypatch.setattr(db, "_async_engine", engine)
    monkeypatch.setattr(db, "_async_session_factory",
                        async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False))
    yield pg_db


def _rows(pg_db) -> list:
    with pg_db.sync.connect() as conn:
        return conn.execute(text(
            "SELECT username, action, resource, patient_id_accessed, details, event_count, aggregate_key "
            "FROM audit_log ORDER BY id")).mappings().all()


def _refusal(username="dr.flood", status=429, route="/stats", patient_id="p1", ip="10.0.0.1", now=NOW):
    return audit_store.record_refusal(username=username, role="physician", method="GET", route=route,
                                      patient_id=patient_id, status=status, ip=ip, user_agent="pytest", now=now)


async def _together(coros) -> list:
    """Run the coroutines concurrently, then close the pool's connections (each asyncio.run is a new loop)."""
    try:
        return await asyncio.gather(*coros)
    finally:
        await db._async_engine.dispose()


# ━━━ schema ━━━

def test_schema_has_the_aggregate_columns_and_budget_table(pg_db):
    with pg_db.sync.connect() as conn:
        cols = {r[0] for r in conn.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'audit_log'"))}
        index = conn.execute(text(
            "SELECT indexdef FROM pg_indexes WHERE indexname = 'ux_audit_aggregate_key'")).scalar_one()
        budget = {r[0] for r in conn.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'audit_refusal_budget'"))}
    assert {"event_count", "aggregate_key"} <= cols
    assert "UNIQUE" in index and "WHERE (aggregate_key IS NOT NULL)" in index
    assert budget == {"window_start", "identity_hash", "used"}


def test_an_older_audit_log_is_upgraded_in_place(pg_db):
    """A table from before this change: the restart adds the columns and index, and old rows count as 1."""
    with pg_db.sync.begin() as conn:
        conn.execute(text("DROP INDEX ux_audit_aggregate_key"))
        conn.execute(text("ALTER TABLE audit_log DROP COLUMN event_count, DROP COLUMN aggregate_key"))
        conn.execute(text("INSERT INTO audit_log (username, role, action) VALUES ('old', 'admin', 'view_audit')"))
    pg_db.init_db()
    pg_db.init_db()
    with pg_db.sync.begin() as conn:
        assert conn.execute(text("SELECT event_count, aggregate_key FROM audit_log")).one() == (1, None)
        assert db.add_audit_aggregate_columns(conn) == []  # nothing left to add, so no lock is taken


# ━━━ concurrent upserts ━━━

def test_concurrent_429s_make_one_row_with_every_request_counted(pooled):
    results = pooled.run(_together(_refusal() for _ in range(300)))
    assert results == ["aggregated"] * 300
    [row] = _rows(pooled)
    assert row["event_count"] == 300
    assert (row["action"], row["resource"], row["patient_id_accessed"]) == ("access_rate_limited", "/stats", None)
    assert row["details"] == {"outcome": "rate_limited", "status": 429, "method": "GET", "aggregate": "minute",
                              "window_start": "2026-11-28T10:15Z"}


def test_concurrent_403s_keep_exactly_the_budget_then_count_the_rest(pooled):
    results = pooled.run(_together(_refusal(status=403, patient_id=f"p{i}") for i in range(100)))
    assert results.count("row") == 30 and results.count("suppressed") == 70
    rows = _rows(pooled)
    single = [r for r in rows if r["aggregate_key"] is None]
    [suppressed] = [r for r in rows if r["aggregate_key"]]
    assert len(single) == 30 and all(r["patient_id_accessed"] for r in single)
    assert suppressed["event_count"] == 70 and suppressed["patient_id_accessed"] is None
    assert suppressed["details"]["aggregate"] == "suppressed" and suppressed["details"]["budget"] == 30
    with pooled.sync.connect() as conn:
        assert conn.execute(text("SELECT used FROM audit_refusal_budget")).scalar_one() == 100
        assert conn.execute(text("SELECT SUM(event_count) FROM audit_log")).scalar_one() == 100


def test_rows_are_per_identity_route_and_minute(pooled):
    later = NOW + timedelta(minutes=1)
    coros = [c for _ in range(5) for c in (_refusal(), _refusal(now=later), _refusal(route="/search"),
                                           _refusal(username="dr.other"),
                                           _refusal(username="anonymous", ip="10.0.0.2"),
                                           _refusal(username="anonymous", ip="10.0.0.3"))]
    pooled.run(_together(coros))
    rows = _rows(pooled)
    assert len(rows) == 6 and {r["event_count"] for r in rows} == {5}


def test_old_budget_windows_are_cleared(pooled):
    pooled.run(_together([_refusal(status=403, now=NOW - timedelta(minutes=10))]))
    pooled.run(_together([_refusal(status=403, username="dr.next")]))
    with pooled.sync.connect() as conn:
        windows = conn.execute(text("SELECT window_start FROM audit_refusal_budget")).scalars().all()
    assert windows == [datetime(2026, 11, 28, 10, 15)]


def test_audit_view_shows_the_count(pooled):
    pooled.run(_together(_refusal() for _ in range(7)))
    [[event]] = pooled.run(_together([db.get_audit_log()]))
    assert event["action"] == "access_rate_limited"
    assert event["details"]["count"] == 7 and event["details"]["aggregate"] == "minute"


# ━━━ end to end ━━━

def test_a_flood_through_the_api_stays_bounded(pg_db, monkeypatch):
    """1,000 rate-limited requests on /stats against the real database: one aggregated row counting all of
    them, and one view_stats row per successful read before the limit."""
    from app.main import app

    monkeypatch.setattr(audit_store, "utcnow", lambda: NOW)
    headers = {"Authorization": "Bearer " + auth.create_token(
        {"username": "dr.flood", "role": "physician", "name": "Dr Flood"})}
    statuses = []
    with patch("app.main.init_db"), patch("app.main.close_db"), patch("app.main.load_models"), \
            TestClient(app) as client:
        app.state.limiter.reset()
        while statuses.count(429) < 1000:
            statuses.append(client.get("/stats", headers=headers).status_code)
            assert len(statuses) < 1200
    rows = _rows(pg_db)
    by_action = {}
    for r in rows:
        by_action.setdefault(r["action"], []).append(r)
    assert set(statuses) == {200, 429}
    assert len(by_action["view_stats"]) == statuses.count(200)
    [flood] = by_action["access_rate_limited"]
    assert flood["event_count"] == 1000
    assert len(rows) == statuses.count(200) + 1


# ━━━ the startup connection check ━━━

def test_check_reads_max_connections_from_postgres(pg_db, monkeypatch):
    with pg_db.sync.connect() as conn:
        max_connections = int(conn.execute(text("SHOW max_connections")).scalar())
    monkeypatch.setattr(db, "_pool_plan", None)
    s = db.get_settings()
    monkeypatch.setattr(s, "db_pool_size", max_connections)  # cannot fit: the overflows must be capped
    plan = pg_db.run(db.check_connection_budget())
    assert (plan.async_overflow, plan.sync_overflow) == (0, 0)
    assert db.pool_plan() == plan
