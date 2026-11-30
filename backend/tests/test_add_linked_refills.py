"""Synthetic linked refills: additive, idempotent, deterministic, and not derived from the answers. Synthetic data only."""
import uuid
from datetime import date, timedelta

import pytest

from app.data.add_linked_refills import (
    EARLY_REFILL_SHARE,
    SOURCE,
    SUPPLY_DAYS,
    simulate,
)

WINDOW = (date(2024, 1, 1), date(2025, 12, 31))


def med(start=date(2023, 6, 1), end=None, name="metformin"):
    return {"medication_id": str(uuid.uuid4()), "medication_name": name, "start_date": start, "end_date": end}


def test_deterministic_per_patient_and_medicine():
    pid, m = str(uuid.uuid4()), med()
    assert simulate(pid, "good", m, WINDOW) == simulate(pid, "good", m, WINDOW)
    assert simulate(pid, "good", m, WINDOW) != simulate(str(uuid.uuid4()), "good", m, WINDOW)


def test_inside_the_window_and_the_medicine_dates_with_catalogue_supply():
    pid = str(uuid.uuid4())
    for arch in ("excellent", "good", "moderate", "poor", "erratic"):
        for m in (med(), med(start=date(2024, 8, 1)), med(end=date(2024, 6, 30))):
            rows = simulate(pid, arch, m, WINDOW)
            assert rows, arch
            last = min(WINDOW[1], m["end_date"] or WINDOW[1])
            assert all(max(WINDOW[0], m["start_date"]) <= r["refill_date"] <= last for r in rows)
            assert {r["supply_days"] for r in rows} <= set(SUPPLY_DAYS) and len({r["supply_days"] for r in rows}) == 1
            assert all(r["actual_gap_days"] >= EARLY_REFILL_SHARE * r["supply_days"] for r in rows[1:])
    assert simulate(pid, "good", med(start=date(2026, 1, 5)), WINDOW) == []   # starts after the history ends


def test_refill_timing_follows_the_archetype():
    """Better adherers run out sooner and refill more often; nothing here reads an answer."""
    def per_year(arch):
        rows = [r for _ in range(300) for r in simulate(str(uuid.uuid4()), arch, med(), WINDOW)]
        return len(rows) / 300 / 2
    rates = [per_year(a) for a in ("excellent", "good", "moderate", "poor")]
    assert rates == sorted(rates, reverse=True) and rates[0] > 1.5 * rates[-1]


# ---------- on Postgres ----------

TABLES = {
    "patients": "patient_id, adherence_archetype",
    "medications": "medication_id, medication_name, start_date, end_date, active",
    "adherence_events": "event_id, event_date, taken, patient_response",
    "encounters": "encounter_id, encounter_date, encounter_type",
    "diagnoses": "diagnosis_id, condition, onset_date",
    "pharmacy_refills": "refill_id, medication_name, refill_date, supply_days, actual_gap_days, pharmacy_name",
}


def _seed(conn, text):
    today = date.today()
    pids = []
    for arch in ("excellent", "poor"):
        pid = uuid.uuid4()
        pids.append(pid)
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, age, adherence_archetype) "
                          "VALUES (:p, 'Synthetic', 'Refills', 60, :a)"), {"p": pid, "a": arch})
        for name, active in (("metformin", True), ("lisinopril", True), ("sertraline", False)):
            conn.execute(text("INSERT INTO medications (medication_id, patient_id, medication_name, start_date, active) "
                              "VALUES (gen_random_uuid(), :p, :m, :d, :a)"),
                         {"p": pid, "m": name, "d": today - timedelta(days=900), "a": active})
        for i in range(0, 700, 2):
            conn.execute(text("INSERT INTO adherence_events (event_id, patient_id, medication_name, event_date, taken, "
                              "patient_response) VALUES (gen_random_uuid(), :p, 'metformin', :d, :t, :r)"),
                         {"p": pid, "d": today - timedelta(days=700 - i), "t": i % 3 > 0, "r": "YES" if i % 3 else "NO"})
        conn.execute(text("INSERT INTO pharmacy_refills (refill_id, patient_id, medication_name, refill_date, supply_days) "
                          "VALUES (gen_random_uuid(), :p, 'omeprazole', :d, 30)"), {"p": pid, "d": today - timedelta(days=400)})
        conn.execute(text("INSERT INTO encounters (encounter_id, patient_id, encounter_date, encounter_type, chief_complaint) "
                          "VALUES (gen_random_uuid(), :p, :d, 'er', 'chest_pain')"), {"p": pid, "d": today - timedelta(days=50)})
        conn.execute(text("INSERT INTO diagnoses (diagnosis_id, patient_id, condition, onset_date) "
                          "VALUES (gen_random_uuid(), :p, 'diabetes_type2', :d)"), {"p": pid, "d": today - timedelta(days=800)})
    return pids


def _snapshot(conn, text, where_refills=""):
    return {t: sorted(map(tuple, conn.execute(text(f"SELECT {cols} FROM {t} {where_refills if t == 'pharmacy_refills' else ''}"))))
            for t, cols in TABLES.items()}


@pytest.mark.postgres
def test_additive_idempotent_and_removable_on_postgres(pg_db):
    from sqlalchemy import text

    from app.data.add_linked_refills import run

    with pg_db.sync.begin() as conn:
        _seed(conn, text)
        before = _snapshot(conn, text)
    assert pg_db.run(run(dry_run=True))["rows"] > 0
    with pg_db.sync.begin() as conn:                     # a dry run writes nothing, not even the column
        assert _snapshot(conn, text) == before
        assert not conn.execute(text("SELECT 1 FROM information_schema.columns WHERE table_name = 'pharmacy_refills' "
                                     "AND column_name = 'source'")).first()

    first = pg_db.run(run())
    assert first["rows"] > 0 and first["after"]["pharmacy_refills"] == before_count(before) + first["rows"]
    with pg_db.sync.begin() as conn:
        assert _snapshot(conn, text, "WHERE source IS NULL") == before          # no existing row changed
        added = conn.execute(text(
            "SELECT r.medication_id = m.medication_id AND m.active AND r.medication_name = m.medication_name "
            "AND r.patient_id = m.patient_id FROM pharmacy_refills r JOIN medications m USING (medication_id) "
            "WHERE r.source = :s"), {"s": SOURCE}).scalars().all()
        assert len(added) == first["rows"] and all(added)                       # linked, active medicines only
        assert conn.execute(text("SELECT COUNT(*) FROM pharmacy_refills WHERE source = :s AND medication_name = "
                                 "'sertraline'"), {"s": SOURCE}).scalar() == 0
        after_first = _snapshot(conn, text)

    again = pg_db.run(run())
    assert again["rows"] == 0 and again["after"] == first["after"]              # a rerun adds nothing
    with pg_db.sync.begin() as conn:
        assert _snapshot(conn, text) == after_first
        conn.execute(text("DELETE FROM pharmacy_refills WHERE source = 'synthetic_linked_v1'"))   # the documented undo
        assert _snapshot(conn, text) == before


def before_count(snapshot):
    return len(snapshot["pharmacy_refills"])


@pytest.mark.postgres
def test_changing_the_answers_does_not_change_the_refills(pg_db):
    from sqlalchemy import text

    from app.data.add_linked_refills import plan
    from app.data.database_pg import get_session

    async def planned():
        async with get_session() as session:
            rows, _ = await plan(session)
        return rows

    with pg_db.sync.begin() as conn:
        _seed(conn, text)
    first = pg_db.run(planned())
    with pg_db.sync.begin() as conn:                     # every YES becomes NO and every NO becomes YES
        conn.execute(text("UPDATE adherence_events SET taken = NOT taken, "
                          "patient_response = CASE WHEN patient_response = 'YES' THEN 'NO' ELSE 'YES' END"))
    assert first and pg_db.run(planned()) == first
