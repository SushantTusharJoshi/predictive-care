"""Connection pools: separate settings for the async request engine and the sync engine, and the startup check
that caps the overflows when both pools plus the reserve would not fit in Postgres's max_connections.

SHOW max_connections is mocked here; tests/test_audit_flood_pg.py reads it from a real Postgres.
"""
import asyncio
import logging
from unittest.mock import MagicMock

import pytest

import app.data.database_pg as db
from app.config import Settings, get_settings

URLS = {"database_url": "postgresql+asyncpg://t@localhost/t", "database_url_sync": "postgresql://t@localhost/t"}


@pytest.fixture()
def no_engines(monkeypatch):
    """Engines and the startup plan start empty, and are put back afterwards."""
    for name in ("_async_engine", "_async_session_factory", "_sync_engine", "_sync_session_factory", "_pool_plan"):
        monkeypatch.setattr(db, name, None)


@pytest.fixture()
def pools(monkeypatch):
    """Set the four pool settings and the reserve on the shared settings object for one test."""
    def set_pools(async_size, async_overflow, sync_size, sync_overflow, reserve=10):
        s = get_settings()
        for name, value in (("db_pool_size", async_size), ("db_max_overflow", async_overflow),
                            ("db_sync_pool_size", sync_size), ("db_sync_max_overflow", sync_overflow),
                            ("db_connection_reserve", reserve)):
            monkeypatch.setattr(s, name, value)
    return set_pools


def _record_engines(monkeypatch) -> dict:
    """Replace both engine constructors; returns the keyword arguments each one was built with."""
    made = {}

    def recorder(name):
        def build(url, **kw):
            made[name] = kw
            return MagicMock()
        return build
    monkeypatch.setattr(db, "create_async_engine", recorder("async"))
    monkeypatch.setattr(db, "create_engine", recorder("sync"))
    return made


# ━━━ settings ━━━

def test_defaults_keep_the_sync_pool_small():
    s = Settings(**URLS)
    assert (s.db_pool_size, s.db_max_overflow) == (20, 10)
    assert (s.db_sync_pool_size, s.db_sync_max_overflow) == (5, 5)
    assert s.db_connection_reserve == 10


def test_each_engine_reads_its_own_variables(monkeypatch):
    for name, value in (("DB_POOL_SIZE", "40"), ("DB_MAX_OVERFLOW", "20"), ("DB_SYNC_POOL_SIZE", "3"),
                        ("DB_SYNC_MAX_OVERFLOW", "2"), ("DB_CONNECTION_RESERVE", "15")):
        monkeypatch.setenv(name, value)
    s = Settings(**URLS)
    assert db.configured_pools(s) == db.PoolPlan(40, 20, 3, 2, 15)


@pytest.mark.parametrize("name, value", [("DB_POOL_SIZE", "0"), ("DB_SYNC_POOL_SIZE", "0"),
                                         ("DB_MAX_OVERFLOW", "-1"), ("DB_SYNC_MAX_OVERFLOW", "-1"),
                                         ("DB_CONNECTION_RESERVE", "-1")])
def test_nonsense_values_are_refused(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError):
        Settings(**URLS)


def test_engines_use_their_own_pool(monkeypatch, no_engines, pools):
    pools(40, 20, 5, 5)
    made = _record_engines(monkeypatch)
    db.get_async_engine()
    db.get_sync_engine()
    assert (made["async"]["pool_size"], made["async"]["max_overflow"]) == (40, 20)
    assert (made["sync"]["pool_size"], made["sync"]["max_overflow"]) == (5, 5)


# ━━━ the cap ━━━

def test_recommended_production_values_fit_in_100():
    plan = db.PoolPlan(40, 20, 5, 5, 10)
    assert (plan.pools, plan.needed) == (70, 80)
    assert db.fit_pools(plan, 100) == (plan, None)


def test_applying_the_load_test_values_to_both_engines_would_not_fit():
    """The problem this fixes: 40 + 20 on both engines is 120 connections, over the default 100."""
    plan = db.PoolPlan(40, 20, 40, 20, 10)
    capped, warning = db.fit_pools(plan, 100)
    assert capped.pools + capped.reserve <= 100
    assert (capped.async_size, capped.sync_size) == (40, 40)
    assert "max_connections is 100" in warning and "130 with the reserve" in warning


def test_overflow_is_shared_in_proportion():
    capped, warning = db.fit_pools(db.PoolPlan(40, 20, 5, 5, 10), 60)
    # room for overflow: 60 - 10 - 40 - 5 = 5, shared 20:5, so sync 1 and async the other 4
    assert (capped.async_overflow, capped.sync_overflow) == (4, 1)
    assert capped.needed == 60
    assert "async 20 -> 4, sync 5 -> 1" in warning
    assert "DB_MAX_OVERFLOW" in warning


def test_exactly_full_is_not_capped():
    plan = db.PoolPlan(40, 20, 5, 5, 10)
    assert db.fit_pools(plan, 80) == (plan, None)
    capped, _ = db.fit_pools(plan, 79)
    assert capped.needed == 79


def test_pool_sizes_alone_too_big_zeroes_overflow_and_says_so():
    capped, warning = db.fit_pools(db.PoolPlan(90, 20, 5, 5, 10), 100)
    assert (capped.async_size, capped.async_overflow, capped.sync_size, capped.sync_overflow) == (90, 0, 5, 0)
    assert "pool sizes alone need 105" in warning and "lower DB_POOL_SIZE" in warning


@pytest.mark.parametrize("max_connections", range(26, 140, 7))
def test_capped_plan_always_fits_when_the_sizes_do(max_connections):
    capped, _ = db.fit_pools(db.PoolPlan(10, 30, 3, 7, 10), max_connections)
    assert capped.needed <= max_connections
    assert 0 <= capped.async_overflow <= 30 and 0 <= capped.sync_overflow <= 7


# ━━━ the startup check, with SHOW max_connections mocked ━━━

class _Probe:
    """A NullPool engine whose one connection answers SHOW max_connections."""

    def __init__(self, value):
        self.value, self.statements, self.disposed = value, [], False

    def connect(self):
        probe = self

        class _Conn:
            async def __aenter__(self):
                if isinstance(probe.value, Exception):
                    raise probe.value
                return self

            async def __aexit__(self, *exc):
                return False

            async def execute(self, stmt):
                probe.statements.append(str(stmt))
                result = MagicMock()
                result.scalar.return_value = probe.value
                return result
        return _Conn()

    async def dispose(self):
        self.disposed = True


@pytest.fixture()
def show(monkeypatch, no_engines):
    def install(value):
        probe = _Probe(value)
        monkeypatch.setattr(db, "create_async_engine", lambda url, **kw: probe)
        return probe
    return install


def test_check_caps_overflow_and_warns(show, pools, caplog, monkeypatch):
    pools(40, 20, 40, 20)
    probe = show("100")
    with caplog.at_level(logging.WARNING, logger="app.data.database_pg"):
        plan = asyncio.run(db.check_connection_budget())
    assert probe.statements == ["SHOW max_connections"] and probe.disposed
    assert plan.needed <= 100
    assert db.pool_plan() == plan  # engines built from now on get the capped overflow
    [record] = caplog.records
    assert "Overflow capped" in record.getMessage()

    made = _record_engines(monkeypatch)
    db.get_async_engine()
    db.get_sync_engine()
    assert made["async"]["max_overflow"] == plan.async_overflow < 20
    assert made["sync"]["max_overflow"] == plan.sync_overflow < 20


def test_check_within_budget_changes_nothing(show, pools, caplog):
    pools(40, 20, 5, 5)
    show("100")
    with caplog.at_level(logging.INFO, logger="app.data.database_pg"):
        plan = asyncio.run(db.check_connection_budget())
    assert plan == db.PoolPlan(40, 20, 5, 5, 10)
    assert db._pool_plan is None
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert "within max_connections 100" in caplog.text


def test_check_that_cannot_connect_keeps_the_configured_pools(show, pools, caplog):
    pools(40, 20, 5, 5)
    probe = show(OSError("connection refused"))
    with caplog.at_level(logging.WARNING, logger="app.data.database_pg"):
        plan = asyncio.run(db.check_connection_budget())
    assert plan == db.PoolPlan(40, 20, 5, 5, 10) and db._pool_plan is None
    assert probe.disposed
    assert "Could not read max_connections (OSError)" in caplog.text


def test_init_db_runs_the_check_before_building_the_engine(monkeypatch, no_engines):
    order = []

    async def check():
        order.append("check")

    def engine():
        order.append("engine")
        raise RuntimeError("stop here")
    monkeypatch.setattr(db, "check_connection_budget", check)
    monkeypatch.setattr(db, "get_async_engine", engine)
    with pytest.raises(RuntimeError, match="stop here"):
        asyncio.run(db.init_db())
    assert order == ["check", "engine"]
