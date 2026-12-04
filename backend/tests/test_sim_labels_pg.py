"""Simulated rows are labelled in a patient record (app/data/database_pg.py, app.sim.provenance.simulated_among): on
a real Postgres with a generated cohort and a simulated catch-up, every row the record shows carries `simulated`,
True exactly for the rows the simulator wrote (both provenance forms), False for the generated history and for rows
the app recorded on simulated days. The flag is the only field added."""
import asyncio
import uuid
from datetime import date, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.postgres

TABLES = {"recent_adherence": ("adherence_events", "event_id"), "vitals": ("vitals", "vital_id"),
          "encounters": ("encounters", "encounter_id")}


def _pinned(day: date):
    class Pinned(date):
        @classmethod
        def today(cls):
            return day
    return Pinned


def _generate(n: int, end: date):
    from app.data import ingest_synthea

    with patch.object(ingest_synthea, "date", _pinned(end)):
        ingest_synthea.generate_fallback(n, rearrange=True)


@pytest.fixture()
def simulated(cohort_db):
    """30 generated patients whose data ends 40 days ago, then the simulated clinic through yesterday."""
    from app.sim import clinic

    _generate(30, date.today() - timedelta(days=40))
    clinic.advance(cohort_db)
    return cohort_db


def _ids(engine, sql: str, **params) -> list:
    with engine.connect() as conn:
        return conn.execute(text(sql), params).scalars().all()


def _app_rows(engine, pid: str, day: date) -> dict:
    """Rows the app records on a simulated day for a simulated patient (random ids, never the simulator's)."""
    out = {t: uuid.uuid4() for t in ("adherence_events", "vitals", "encounters", "pharmacy_refills")}
    with engine.begin() as conn:
        p = {"p": pid, "d": day}
        conn.execute(text("INSERT INTO adherence_events (event_id, patient_id, medication_name, event_date, taken) "
                          "VALUES (:i, CAST(:p AS uuid), 'metformin', :d, true)"), {**p, "i": out["adherence_events"]})
        conn.execute(text("INSERT INTO vitals (vital_id, patient_id, vital_date) VALUES (:i, CAST(:p AS uuid), :d)"),
                     {**p, "i": out["vitals"]})
        conn.execute(text("INSERT INTO encounters (encounter_id, patient_id, encounter_date, encounter_type) "
                          "VALUES (:i, CAST(:p AS uuid), :d, 'office')"), {**p, "i": out["encounters"]})
        conn.execute(text("INSERT INTO pharmacy_refills (refill_id, patient_id, medication_name, refill_date) "
                          "VALUES (:i, CAST(:p AS uuid), 'metformin', :d)"), {**p, "i": out["pharmacy_refills"]})
    return out


def _record_ids(engine, pid: str, key: str) -> list:
    """The row ids behind a record list, in the order the record shows them (same queries as get_patient_detail)."""
    table, col = TABLES[key]
    if key == "recent_adherence":
        return _ids(engine, f"SELECT {col} FROM {table} WHERE patient_id = CAST(:p AS uuid) AND event_date >= :d "
                            "ORDER BY event_date", p=pid, d=date.today() - timedelta(days=30))
    day = "vital_date" if key == "vitals" else "encounter_date"
    return _ids(engine, f"SELECT {col} FROM {table} WHERE patient_id = CAST(:p AS uuid) ORDER BY {day} DESC LIMIT 20",
                p=pid)


def test_record_rows_say_which_are_simulated(simulated):
    import app.data.database_pg as db
    from app.sim import provenance

    engine = simulated
    with engine.connect() as conn:
        sim = {t: provenance.simulated_ids(conn, t) for t in ("adherence_events", "vitals", "encounters",
                                                               "pharmacy_refills")}
    # a patient with a simulated refill (not every patient runs out of supply in 39 days)
    pid = _ids(engine, "SELECT patient_id::text FROM pharmacy_refills WHERE refill_id = ANY(:ids) "
                       "ORDER BY patient_id LIMIT 1", ids=sorted(sim["pharmacy_refills"]))[0]
    app_rows = _app_rows(engine, pid, date.today() - timedelta(days=2))

    record = asyncio.run(db.get_patient_detail(pid))
    refills = asyncio.run(db.get_patient_refills(pid))
    seen = {"simulated": 0, "not": 0}
    for key, (table, _) in TABLES.items():
        rows, ids = record[key], _record_ids(engine, pid, key)
        assert len(rows) == len(ids) > 0, key
        for row, row_id in zip(rows, ids, strict=True):
            assert row["simulated"] is (row_id in sim[table]), (key, row_id)
            seen["simulated" if row["simulated"] else "not"] += 1
        assert app_rows[table] in ids and not rows[ids.index(app_rows[table])]["simulated"], key
    assert seen["simulated"] > 0 and seen["not"] > 0   # both kinds are on this record
    refill_ids = _ids(engine, "SELECT refill_id FROM pharmacy_refills WHERE patient_id = CAST(:p AS uuid) "
                              "ORDER BY refill_date DESC LIMIT 20", p=pid)
    assert [r["simulated"] for r in refills] == [i in sim["pharmacy_refills"] for i in refill_ids]
    assert any(r["simulated"] for r in refills)

    # the flag is the only field added: no new data on the record
    enc = record["encounters"][0]
    assert set(enc) == {"encounter_id", "encounter_date", "encounter_type", "chief_complaint", "simulated"}
    assert set(refills[0]) == {"medication_name", "refill_date", "supply_days", "expected_gap_days",
                               "actual_gap_days", "pharmacy_name", "simulated"}


def test_simulated_among_reads_both_provenance_forms(cohort_db, monkeypatch):
    """Days written in the old per-row form (sim_rows) and in the seeded-ids form give the same answer as
    simulated_ids, for a page of rows."""
    from app.sim import clinic, provenance

    end = date.today() - timedelta(days=20)
    _generate(20, end)
    with monkeypatch.context() as mp:
        mp.setattr(clinic, "PROVENANCE_FORM", provenance.FORM_ROWS)
        clinic.advance(cohort_db, to=end + timedelta(days=8))
    clinic.advance(cohort_db)
    with cohort_db.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM sim_rows")).scalar() > 0
        origin = conn.execute(text("SELECT MIN(day) FROM sim_days")).scalar()   # the first simulated day
        for table, col in provenance.ID_COLUMN.items():
            every = provenance.simulated_ids(conn, table)
            day = provenance.DATE_COLUMN[table]
            later = conn.execute(text(f"SELECT {col} FROM {table} WHERE {day} >= :d ORDER BY {col} LIMIT 40"),
                                 {"d": origin}).scalars().all()
            before = conn.execute(text(f"SELECT {col} FROM {table} WHERE {day} < :d ORDER BY {day} DESC LIMIT 20"),
                                  {"d": origin}).scalars().all()
            got = provenance.simulated_among(conn, table, later + before)
            assert got == {i for i in later if i in every} and got, table
            assert not got & set(before), table   # the generated history is never simulated
        assert provenance.simulated_among(conn, "vitals", []) == set()
        with pytest.raises(ValueError):
            provenance.simulated_among(conn, "patients", [uuid.uuid4()])


def test_reminder_dose_reports_say_which_are_simulated(simulated):
    """The Reminders tab builds "Taken, last 7 days" and "Missed on" from these rows, so they carry the same flag."""
    import app.data.database_pg as db
    from app.sim import provenance

    engine = simulated
    with engine.connect() as conn:
        sim = provenance.simulated_ids(conn, "adherence_events")
    # a patient with a simulated report in the last 7 days for one of their active medications (what the tab shows)
    pid = _ids(engine, "SELECT a.patient_id::text FROM adherence_events a JOIN medications m "
                       "ON m.patient_id = a.patient_id AND m.medication_name = a.medication_name AND m.active "
                       "WHERE a.event_id = ANY(:ids) AND a.event_date >= :d ORDER BY a.patient_id LIMIT 1",
               ids=sorted(sim), d=date.today() - timedelta(days=7))[0]
    app_row = _app_rows(engine, pid, date.today() - timedelta(days=2))["adherence_events"]
    with engine.begin() as conn:   # make the app-recorded report belong to an active medication of this patient
        med = conn.execute(text("SELECT medication_name FROM medications WHERE patient_id = CAST(:p AS uuid) "
                                "AND active ORDER BY medication_name LIMIT 1"), {"p": pid}).scalar()
        conn.execute(text("UPDATE adherence_events SET medication_name = :m WHERE event_id = :i"),
                     {"m": med, "i": app_row})

    meds = asyncio.run(db.get_medication_reminders(pid))["medications"]
    flags = {"simulated": 0, "not": 0}
    for m in meds:
        rows = m["recent_adherence"]
        with engine.connect() as conn:
            stored = conn.execute(text("SELECT event_id, event_date FROM adherence_events "
                                       "WHERE patient_id = CAST(:p AS uuid) AND medication_name = :m "
                                       "AND event_date >= :d"),
                                  {"p": pid, "m": m["medication_name"], "d": date.today() - timedelta(days=7)}).all()
        assert len(rows) == len(stored)
        # the same (day, flag) pairs: rows of one day may come back in any order
        got = sorted((r["event_date"], r["simulated"]) for r in rows)
        want = sorted((str(d), i in sim) for i, d in stored)
        assert got == want, m["medication_name"]
        for r in rows:
            flags["simulated" if r["simulated"] else "not"] += 1
    assert flags["simulated"] > 0 and flags["not"] > 0   # simulated reports and the app-recorded one
