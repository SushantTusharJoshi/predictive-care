"""SqlAlertStore on a real Postgres (PC_TEST_DATABASE_URL, see tests/conftest.py): the sweep's first-sight baseline
and idempotency, the race guard, the full-run missed-dose query with its recency bound, care-team scoping of the
list and the single acknowledgement."""
import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from app.data.models_care_alerts import SqlAlertStore
from app.services import care_alerts as rules

pytestmark = pytest.mark.postgres
P1, P2, P3 = (str(uuid.UUID(int=i)) for i in (1, 2, 3))
THRESHOLDS = {"er_visit_30d": 0.06}
LATEST_ENCOUNTER = date(2026, 5, 19)   # data anchor = 2026-05-20


def _doses(conn, pid, med_name, pattern, start):
    med = uuid.uuid4()
    conn.execute(text("INSERT INTO medications (medication_id, patient_id, medication_name, active) "
                      "VALUES (:m, :p, :n, true)"), {"m": med, "p": pid, "n": med_name})
    for i, taken in enumerate(pattern):
        conn.execute(text("INSERT INTO adherence_events (event_id, patient_id, medication_id, medication_name, "
                          "event_date, taken) VALUES (:e, :p, :m, :n, :d, :t)"),
                     {"e": uuid.uuid4(), "p": pid, "m": med, "n": med_name, "d": start + timedelta(days=i),
                      "t": bool(taken)})


def _seed(pg_db):
    with pg_db.sync.begin() as conn:
        for i, pid in enumerate((P1, P2, P3), start=1):
            conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, mrn) "
                              "VALUES (:p, 'F', 'L', :mrn)"), {"p": pid, "mrn": f"PC-T{i}"})
        conn.execute(text("INSERT INTO encounters (encounter_id, patient_id, encounter_date, encounter_type) "
                          "VALUES (gen_random_uuid(), :p, :d, 'office')"), {"p": P1, "d": LATEST_ENCOUNTER})
        conn.execute(text("INSERT INTO care_team (patient_id, staff_username, role) VALUES "
                          "(:p1, 'dr.a', 'physician'), (:p1, 'rn.a', 'nurse'), (:p2, 'rn.b', 'nurse')"),
                     {"p1": P1, "p2": P2})
        # P1: taken once, then 12 misses in a row up to the day before the anchor (one long run, recent)
        _doses(conn, P1, "furosemide", [1] + [0] * 12, date(2026, 5, 6))
        # P2: an old run of misses, long before the anchor (not recent)
        _doses(conn, P2, "lisinopril", [1, 0, 0, 0, 0], date(2026, 3, 1))


def _assess(er):
    return rules.assess({"er_visit_30d": er}, {"er_visit_30d": True}, THRESHOLDS)


def test_sweep_baseline_changes_and_outreach(pg_db):
    _seed(pg_db)
    store, run = SqlAlertStore(), pg_db.run
    assert store.data_anchor() == date(2026, 5, 20)
    runs = {(r["patient_id"], r["medication_name"]): r for r in store.missed_runs([P1, P2])}
    assert runs[(P1, "furosemide")]["missed"] == 12 and runs[(P1, "furosemide")]["run_start"] == date(2026, 5, 7)
    assert runs[(P2, "lisinopril")]["last_miss"] == date(2026, 3, 5)

    first = rules.sweep(store, {P1: _assess(0.9), P2: _assess(0.01), P3: _assess(0.9)}, "v1")
    # first sight raises nothing: no risk alert, and P1's run that already needs outreach is recorded, not raised
    # (P3 has no care team; P2's run is old)
    assert first["created"] == [] and first["first_seen"] == 2 and first["outreach_recorded_silently"] == 1
    assert store.outreach_baselined() == {P1, P2}
    assert rules.sweep(store, {P1: _assess(0.9), P2: _assess(0.01), P3: _assess(0.9)}, "v1")["created"] == []

    # a new run after the first sweep: a dose taken ends the old run, then 3 misses, with newer data
    med = None
    with pg_db.sync.begin() as conn:
        med = conn.execute(text("SELECT medication_id FROM medications WHERE patient_id = :p"), {"p": P1}).scalar()
        conn.execute(text("INSERT INTO encounters (encounter_id, patient_id, encounter_date, encounter_type) "
                          "VALUES (gen_random_uuid(), :p, '2026-05-29', 'office')"), {"p": P1})
        for day, taken in (("2026-05-20", True), ("2026-05-21", False), ("2026-05-22", False),
                           ("2026-05-23", False)):
            conn.execute(text("INSERT INTO adherence_events (event_id, patient_id, medication_id, medication_name, "
                              "event_date, taken) VALUES (gen_random_uuid(), :p, :m, 'furosemide', :d, :t)"),
                         {"p": P1, "m": med, "d": day, "t": taken})
    new_run = rules.sweep(store, {P1: _assess(0.9), P2: _assess(0.01)}, "v1")
    assert [(a["kind"], a["details"]["first_missed"]) for a in new_run["created"]] == [("missed_doses", "2026-05-21")]

    # a real change raises exactly one alert
    changed = rules.sweep(store, {P1: _assess(0.9), P2: _assess(0.5)}, "v1")
    assert [(a["severity"], a["route_role"]) for a in changed["created"]] == [("moderate", "nurse")]

    # a stale state loses: nothing is written
    assert store.apply_level(P1, {"level": "low", "seq": 0}, "moderate", "v1",
                             rules.risk_alert(P1, {"level": "low", "seq": 0}, _assess(0.5), "v1")) is False
    with pg_db.sync.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM care_alerts")).scalar() == 2

    # the run grows by more misses: still one outreach item
    with pg_db.sync.begin() as conn:
        conn.execute(text("INSERT INTO adherence_events (event_id, patient_id, medication_id, medication_name, "
                          "event_date, taken) VALUES (gen_random_uuid(), :p, :m, 'furosemide', '2026-05-24', false)"),
                     {"p": P1, "m": med})
    assert rules.sweep(store, {P1: _assess(0.9), P2: _assess(0.5)}, "v1")["created"] == []

    # scoping: the nurse of P2 sees the moderate alert, the nurse of P1 sees the outreach item, the physician none
    assert run(store.list_for(username="dr.a", role="physician", all_patients=False, limit=50,
                              include_acknowledged=False)) == []
    p1_nurse = run(store.list_for(username="rn.a", role="nurse", all_patients=False, limit=50,
                                  include_acknowledged=False))
    assert [(a["kind"], a["mrn"]) for a in p1_nurse] == [("missed_doses", "PC-T1")]
    p2_nurse = run(store.list_for(username="rn.b", role="nurse", all_patients=False, limit=50,
                                  include_acknowledged=False))
    assert [(a["kind"], a["mrn"]) for a in p2_nurse] == [("risk_change", "PC-T2")]
    assert len(run(store.list_for(username="admin", role="admin", all_patients=True, limit=50,
                                  include_acknowledged=False))) == 2

    # acknowledged once, by the routed role on the care team only
    alert_id = p2_nurse[0]["id"]
    assert run(store.acknowledge(alert_id, username="rn.a", role="nurse")) is None
    assert run(store.acknowledge(alert_id, username="rn.b", role="nurse"))["id"] == alert_id
    assert run(store.acknowledge(alert_id, username="rn.b", role="nurse")) is None

    # a drop to low goes to the coordinator queue
    later = rules.sweep(store, {P2: _assess(0.01)}, "v1")
    assert [(a["severity"], a["route_role"]) for a in later["created"]] == [("low", "coordinator")]
