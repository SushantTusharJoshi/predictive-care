"""NFR-4.2.1: the wearables read query (app/routers/wearables.readings) on a real Postgres with the startup schema.
Skipped unless PC_TEST_DATABASE_URL is set (see tests/conftest.py)."""
import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from app.routers import wearables

pytestmark = pytest.mark.postgres

TODAY = date(2026, 12, 3)


def _patient(conn) -> str:
    pid = uuid.uuid4()
    conn.execute(text("INSERT INTO patients (patient_id, mrn, first_name, last_name, gender) "
                      "VALUES (:p, :m, 'Ana', 'Diaz', 'F')"), {"p": pid, "m": f"PC-{uuid.uuid4().int % 10**7:07d}"})
    return str(pid)


def _day(conn, pid: str, day: date, steps: int, source: str | None = None) -> None:
    cols, vals = ("patient_id, day, steps, resting_hr, sleep_hours", ":p, :d, :s, 64, 7.2")
    params = {"p": pid, "d": day, "s": steps}
    if source:
        cols, vals, params = cols + ", source", vals + ", :src", {**params, "src": source}
    conn.execute(text(f"INSERT INTO wearable_daily ({cols}) VALUES ({vals})"), params)


def test_window_oldest_first_one_patient_only_and_labelled(pg_db):
    with pg_db.sync.begin() as conn:
        pid, other = _patient(conn), _patient(conn)
        for back in (0, 29, 30, 89, 90):
            _day(conn, pid, TODAY - timedelta(days=back), 1000 + back)
        _day(conn, other, TODAY, 9999)
    last_30 = pg_db.run(wearables.readings(pid, 30, today=TODAY))
    assert [r["steps"] for r in last_30] == [1029, 1000]          # today and 29 days back; oldest first
    assert last_30[-1] == {"day": TODAY.isoformat(), "steps": 1000, "resting_hr": 64, "sleep_hours": 7.2,
                           "source": "simulated", "simulated": True}   # the column default is 'simulated'
    assert [r["steps"] for r in pg_db.run(wearables.readings(pid, 90, today=TODAY))] == [1089, 1030, 1029, 1000]
    assert pg_db.run(wearables.readings(str(uuid.uuid4()), 90, today=TODAY)) == []


def test_a_recorded_row_is_not_called_simulated(pg_db):
    with pg_db.sync.begin() as conn:
        pid = _patient(conn)
        _day(conn, pid, TODAY, 5000, source="recorded")
    [row] = pg_db.run(wearables.readings(pid, 30, today=TODAY))
    assert row["source"] == "recorded" and row["simulated"] is False
