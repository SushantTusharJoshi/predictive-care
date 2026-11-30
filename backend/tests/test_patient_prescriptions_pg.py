"""Patient prescription uploads on a real Postgres (the schema init_db creates): confirm adds the medication and
its reminder times in one transaction, and reject adds nothing. Skipped unless PC_TEST_DATABASE_URL is set.
"""
import uuid
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from starlette.testclient import TestClient

from app.data import patient_rx_store as store
from app.services.reminders import get_patient_reminder_schedule
from tests.conftest import auth_header

pytestmark = pytest.mark.postgres

FIELDS = {"drug_name": "lisinopril", "strength": "10 mg", "dose": "1 tablet", "frequency": "twice_daily",
          "date": "2026-11-01"}


def _patient(pg_db, username=None) -> str:
    pid = uuid.uuid4()
    with pg_db.sync.begin() as conn:
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, age) VALUES (:p, 'Ana', 'Diaz', 70)"),
                     {"p": pid})
        if username:
            conn.execute(text("INSERT INTO patient_accounts (username, patient_id, email) VALUES (:u, :p, :e)"),
                         {"u": username, "p": pid, "e": f"{username}@example.test"})
    return str(pid)


def _count(pg_db, table: str, pid: str) -> int:
    with pg_db.sync.connect() as conn:
        return conn.execute(text(f"SELECT count(*) FROM {table} WHERE patient_id = :p"), {"p": pid}).scalar()


def test_table_holds_no_image_column(pg_db):
    with pg_db.sync.connect() as conn:
        types = conn.execute(text("SELECT data_type FROM information_schema.columns "
                                  "WHERE table_name = 'patient_prescriptions'")).scalars().all()
    assert types and "bytea" not in types


def test_confirm_adds_medication_and_reminders_together(pg_db):
    pid = _patient(pg_db)
    row = pg_db.run(store.create_pending(pid, FIELDS, "valid", 0.93, False, "patient1"))
    assert _count(pg_db, "medications", pid) == 0
    assert pg_db.run(store.list_pending())[0]["patient_name"] == "Ana Diaz"

    done = pg_db.run(store.confirm(row["id"], FIELDS, "ph.chen"))
    assert done["status"] == "confirmed" and done["reminder_times"] == ["08:00", "20:00"]
    with pg_db.sync.begin() as conn:   # the claim reliability state learned the new medicine in the same transaction
        state = conn.execute(text("SELECT state FROM claim_reliability_state WHERE patient_id = :p"), {"p": pid}).scalar()
    assert "lisinopril" in state["meds"]
    schedule = pg_db.run(get_patient_reminder_schedule(pid))
    assert [s["dose_time"] for s in schedule if s["medication_name"] == "lisinopril"] == ["08:00", "20:00"]
    assert pg_db.run(store.list_for_patient(pid))[0]["reminder_times"] == ["08:00", "20:00"]
    assert pg_db.run(store.list_pending()) == []
    with pytest.raises(store.NotPending):
        pg_db.run(store.confirm(row["id"], FIELDS, "ph.chen"))
    assert _count(pg_db, "medications", pid) == 1


def test_a_failed_confirm_leaves_nothing_behind(pg_db):
    pid = _patient(pg_db)
    row = pg_db.run(store.create_pending(pid, FIELDS, "valid", 0.93, False, "patient1"))
    # decided_by longer than its column fails after the medication row was written: both roll back
    with pytest.raises(DBAPIError):
        pg_db.run(store.confirm(row["id"], FIELDS, "x" * 300))
    assert _count(pg_db, "medications", pid) == 0
    assert pg_db.run(store.get(row["id"]))["status"] == "pending"


def test_reject_adds_nothing(pg_db):
    pid = _patient(pg_db)
    row = pg_db.run(store.create_pending(pid, FIELDS, "expired", 0.88, True, "patient1"))
    done = pg_db.run(store.reject(row["id"], "This prescription is out of date", "ph.chen"))
    assert done["status"] == "rejected" and done["reject_reason"] == "This prescription is out of date"
    assert _count(pg_db, "medications", pid) == 0
    assert pg_db.run(get_patient_reminder_schedule(pid)) == []


def test_pharmacist_confirm_shows_on_the_patients_next_load(pg_db):
    pid = _patient(pg_db, "patient1")
    row = pg_db.run(store.create_pending(pid, FIELDS, "valid", 0.93, False, "patient1"))
    from app.main import app

    with patch("app.main.init_db"), patch("app.main.close_db"), patch("app.main.load_models"), \
            TestClient(app) as http:
        app.state.limiter.reset()

        def login(u):
            return auth_header(http.post("/auth/login", json={"username": u, "password": u}).json()["token"])

        ph, me = login("ph.chen"), login("patient1")
        queue = http.get("/prescriptions/patient-uploads", headers=ph).json()["uploads"]
        assert [q["id"] for q in queue] == [row["id"]]
        resp = http.post(f"/prescriptions/patient-uploads/{row['id']}/confirm", json={}, headers=ph)
        assert resp.status_code == 200, resp.text
        mine = http.get("/patients/me/prescriptions", headers=me).json()["uploads"]
        assert mine[0]["status_text"] == "confirmed" and mine[0]["reminder_times"] == ["08:00", "20:00"]
        schedule = http.get(f"/patients/{pid}/reminder-schedule", headers=me).json()["schedule"]
        assert {s["dose_time"] for s in schedule if s["medication_name"] == "lisinopril"} == {"08:00", "20:00"}
