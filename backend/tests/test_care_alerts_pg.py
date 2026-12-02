"""SqlAlertStore on a real Postgres (PC_TEST_DATABASE_URL, see tests/conftest.py): the sweep's idempotency, the race
guard, the missed-dose query, care-team scoping of the list and the single acknowledgement."""
import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from app.data.models_care_alerts import SqlAlertStore
from app.services import care_alerts as rules

pytestmark = pytest.mark.postgres
P1, P2, P3 = (str(uuid.UUID(int=i)) for i in (1, 2, 3))
THRESHOLDS = {"er_visit_30d": 0.06}


def _seed(pg_db):
    with pg_db.sync.begin() as conn:
        for i, pid in enumerate((P1, P2, P3), start=1):
            conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, mrn) "
                              "VALUES (:p, 'F', 'L', :mrn)"), {"p": pid, "mrn": f"PC-T{i}"})
        conn.execute(text("INSERT INTO care_team (patient_id, staff_username, role) VALUES "
                          "(:p1, 'dr.a', 'physician'), (:p1, 'rn.a', 'nurse'), (:p2, 'rn.b', 'nurse')"),
                     {"p1": P1, "p2": P2})
        med = uuid.uuid4()
        conn.execute(text("INSERT INTO medications (medication_id, patient_id, medication_name, active) "
                          "VALUES (:m, :p, 'furosemide', true)"), {"m": med, "p": P1})
        for i, taken in enumerate([True, True, False, False, False]):
            conn.execute(text("INSERT INTO adherence_events (event_id, patient_id, medication_id, medication_name, "
                              "event_date, taken) VALUES (:e, :p, :m, 'furosemide', :d, :t)"),
                         {"e": uuid.uuid4(), "p": P1, "m": med, "d": date(2026, 5, 1) + timedelta(days=i),
                          "t": taken})


def test_sweep_is_idempotent_and_scoped(pg_db):
    _seed(pg_db)
    store, run = SqlAlertStore(), pg_db.run
    high = rules.assess({"er_visit_30d": 0.3}, {"er_visit_30d": True}, THRESHOLDS)
    low = rules.assess({"er_visit_30d": 0.01}, {"er_visit_30d": True}, THRESHOLDS)

    first = rules.sweep(store, {P1: high, P2: low, P3: high}, "v1")
    # P3 has no care team; P2 is low on first sight; P1 high plus the furosemide outreach item
    assert sorted((a["kind"], a["route_role"]) for a in first["created"]) == [("missed_doses", "nurse"),
                                                                              ("risk_change", "physician")]
    assert rules.sweep(store, {P1: high, P2: low, P3: high}, "v1")["created"] == []
    # a stale state loses: nothing is written
    assert store.apply_level(P1, {"level": "low", "seq": 0}, "moderate", "v1",
                             rules.risk_alert(P1, {"level": "low", "seq": 0}, high, "v1")) is False
    with pg_db.sync.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM care_alerts")).scalar() == 2

    # the physician on P1's team sees its alert; the nurse of another patient sees nothing
    mine = run(store.list_for(username="dr.a", role="physician", all_patients=False, limit=50,
                              include_acknowledged=False))
    assert [(a["kind"], a["mrn"]) for a in mine] == [("risk_change", "PC-T1")]
    assert run(store.list_for(username="rn.b", role="nurse", all_patients=False, limit=50,
                              include_acknowledged=False)) == []
    outreach = run(store.list_for(username="rn.a", role="nurse", all_patients=False, limit=50,
                                  include_acknowledged=False))
    assert outreach[0]["details"]["missed_in_a_row"] == 3
    assert len(run(store.list_for(username="admin", role="admin", all_patients=True, limit=50,
                                  include_acknowledged=False))) == 2

    # acknowledged once, by the routed role on the care team only
    alert_id = mine[0]["id"]
    assert run(store.acknowledge(alert_id, username="rn.a", role="nurse")) is None
    assert run(store.acknowledge(alert_id, username="dr.a", role="physician"))["id"] == alert_id
    assert run(store.acknowledge(alert_id, username="dr.a", role="physician")) is None

    # a drop to low goes to the coordinator queue
    later = rules.sweep(store, {P1: low}, "v1")
    assert [(a["severity"], a["route_role"]) for a in later["created"]] == [("low", "coordinator")]
