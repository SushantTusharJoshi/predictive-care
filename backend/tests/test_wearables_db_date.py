"""NFR-4.2.1: the wearables window ends on the database's date (CURRENT_DATE), the same clock the trust score's 30, 60
and 90-day windows use (app/services/trust_score.py, app/services/trust_device.py), not the API server's local date.
Near midnight the two can differ by a day, and the card would then disagree with the trust score's device signal.
The Postgres check is in tests/test_wearables_pg.py style: skipped unless PC_TEST_DATABASE_URL is set.
"""
import uuid
from contextlib import asynccontextmanager
from datetime import date, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.dialects import postgresql

import app.data.database_pg as db
from app.routers import wearables

PID = "00000000-0000-0000-0000-0000000000b1"


class _Rows:
    def scalars(self):
        return self

    def all(self):
        return []


@pytest.fixture()
def captured(monkeypatch):
    statements = []

    class Session:
        async def execute(self, statement):
            statements.append(str(statement.compile(dialect=postgresql.dialect(),
                                                    compile_kwargs={"literal_binds": True})))
            return _Rows()

    @asynccontextmanager
    async def session():
        yield Session()

    monkeypatch.setattr(db, "get_session", session)
    return statements


@pytest.mark.parametrize("days", [30, 90])
def test_the_window_is_counted_from_the_database_date(captured, days):
    import asyncio

    assert asyncio.run(wearables.readings(PID, days)) == []
    [sql] = captured
    assert "CURRENT_DATE" in sql.upper() and f"- {days - 1}" in sql
    assert date.today().isoformat() not in sql          # never the API server's own date


def test_an_explicit_day_still_works_for_tests(captured):
    import asyncio

    asyncio.run(wearables.readings(PID, 30, today=date(2026, 12, 3)))
    [sql] = captured
    assert "2026-11-04" in sql and "CURRENT_DATE" not in sql.upper()


@pytest.mark.postgres
def test_on_postgres_the_server_clock_does_not_move_the_window(pg_db, monkeypatch):
    """The API server's date is pushed 5 days ahead of the database's: the 30-day window still ends on the
    database's today, so a reading 29 days before it is in and one 30 days before it is out."""
    with pg_db.sync.begin() as conn:
        db_today = conn.execute(text("SELECT CURRENT_DATE")).scalar()
        pid = uuid.uuid4()
        conn.execute(text("INSERT INTO patients (patient_id, mrn, first_name, last_name, gender) "
                          "VALUES (:p, 'PC-0000777', 'Ana', 'Diaz', 'F')"), {"p": pid})
        for back in (0, 29, 30):
            conn.execute(text("INSERT INTO wearable_daily (patient_id, day, steps, resting_hr, sleep_hours) "
                              "VALUES (:p, :d, :s, 64, 7.2)"), {"p": pid, "d": db_today - timedelta(days=back),
                                                                 "s": 1000 + back})

    class AheadDate(date):
        @classmethod
        def today(cls):
            return db_today + timedelta(days=5)

    monkeypatch.setattr(wearables, "date", AheadDate)
    rows = pg_db.run(wearables.readings(str(pid), 30))
    assert [r["steps"] for r in rows] == [1029, 1000]
