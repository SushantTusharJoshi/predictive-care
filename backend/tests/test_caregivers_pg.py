"""FR-3.3.5 caregiver portal on a real Postgres (PC_TEST_DATABASE_URL, see tests/conftest.py): the SqlCaregiverStore,
the caregiver login lookup and the summary query, end to end through the API with the real database.
"""
import uuid
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import text
from starlette.testclient import TestClient

from app.data.models_caregivers import SqlCaregiverStore
from app.routers import caregivers as routes
from app.services.auth import pwd_ctx
from app.services.caregivers import CaregiverService
from app.services.email_sender import SendResult
from tests.conftest import auth_header, login

pytestmark = pytest.mark.postgres

P1, P2, P_DEMO = (str(uuid.UUID(int=0xC1)), str(uuid.UUID(int=0xC2)), str(uuid.UUID(int=0xC3)))
PATIENT_EMAIL = "real.patient@example.org"
PATIENT_PASSWORD = "a-long-patient-password"
CARER = "family.member@example.org"
CARER_PASSWORD = "a-long-caregiver-password"
SECRET_WORDS = ("Sentinelname", "Sentineldx", "999 mg", "Sentinel note", "0.123")


class Sender:
    name = "console"

    def __init__(self):
        self.sent = []

    def send(self, message):
        self.sent.append(message)
        return SendResult(provider="console", verification_link=message.link)


def _seed(pg_db) -> None:
    today = date.today()
    with pg_db.sync.begin() as conn:
        for pid, mrn in ((P1, "PC-0000901"), (P2, "PC-0000902"), (P_DEMO, "PC-0000903")):
            conn.execute(text("INSERT INTO patients (patient_id, mrn, first_name, last_name) "
                              "VALUES (:pid, :mrn, 'Sentinelname', 'Last')"), {"pid": pid, "mrn": mrn})
            conn.execute(text("INSERT INTO diagnoses (diagnosis_id, patient_id, condition) "
                              "VALUES (gen_random_uuid(), :pid, 'Sentineldx')"), {"pid": pid})
            med = str(uuid.uuid4())
            conn.execute(text(
                "INSERT INTO medications (medication_id, patient_id, medication_name, dosage, frequency, active, "
                "reminder_time_1, reminder_time_2) VALUES (:mid, :pid, 'Metformin', '999 mg', 'twice', true, "
                "'20:00', '08:00')"), {"mid": med, "pid": pid})
            conn.execute(text(
                "INSERT INTO medications (medication_id, patient_id, medication_name, dosage, active, reminder_time_1) "
                "VALUES (gen_random_uuid(), :pid, 'Stopped', '1 mg', false, '09:00')"), {"pid": pid})
            # a stopped medicine with answers: they count in the overall rates, its name is never shown
            conn.execute(text(
                "INSERT INTO adherence_events (event_id, patient_id, medication_name, event_date, taken) "
                "VALUES (gen_random_uuid(), :pid, 'Stopped', :d, true)"), {"pid": pid, "d": today - timedelta(days=60)})
            # 10 answers in the last 10 days, 8 taken; 2 more 40 days back, both missed
            for days, taken in [(d, d not in (3, 7)) for d in range(1, 11)] + [(40, False), (41, False)]:
                conn.execute(text(
                    "INSERT INTO adherence_events (event_id, patient_id, medication_id, medication_name, event_date, "
                    "taken, patient_response, reason_if_no) VALUES (gen_random_uuid(), :pid, :mid, 'Metformin', :d, "
                    ":t, :r, :why)"),
                    {"pid": pid, "mid": med, "d": today - timedelta(days=days), "t": taken,
                     "r": "YES" if taken else "NO", "why": None if taken else "Sentinel note"})
            conn.execute(text("INSERT INTO trust_scores (patient_id, medication_name, score) "
                              "VALUES (:pid, 'Metformin', 0.123)"), {"pid": pid})
            # an approved visit whose window is over: not upcoming
            conn.execute(text(
                "INSERT INTO scheduling_recommendations (recommendation_id, patient_id, recommended_visit_type, "
                "recommended_window_start, recommended_window_end, status) VALUES (gen_random_uuid(), :pid, "
                "'past_visit', :s, :e, 'approved')"),
                {"pid": pid, "s": today - timedelta(days=20), "e": today - timedelta(days=10)})
            for status, kind in (("pending", "urgent_care"), ("approved", "primary_care")):
                conn.execute(text(
                    "INSERT INTO scheduling_recommendations (recommendation_id, patient_id, prediction_type, "
                    "predicted_probability, recommended_visit_type, recommended_window_start, recommended_window_end, "
                    "status) VALUES (gen_random_uuid(), :pid, 'er_visit_30d', 0.123, :kind, :s, :e, :status)"),
                    {"pid": pid, "kind": kind, "s": today + timedelta(days=3), "e": today + timedelta(days=10),
                     "status": status})
        conn.execute(text("INSERT INTO patient_accounts (username, patient_id, email, password_hash) "
                          "VALUES (:u, :pid, :u, :h)"),
                     {"u": PATIENT_EMAIL, "pid": P1, "h": pwd_ctx.hash(PATIENT_PASSWORD)})
        conn.execute(text("INSERT INTO patient_accounts (username, patient_id, email) "
                          "VALUES ('patient1', :pid, 'patient1@example.test')"), {"pid": P_DEMO})


@pytest.fixture()
def api(pg_db):
    from app.main import app

    _seed(pg_db)
    sender = Sender()
    routes.set_caregiver_service(CaregiverService(store=SqlCaregiverStore(), sender=sender,
                                                  accept_url="http://localhost:3000/caregiver/accept"))
    with patch("app.main.init_db"), patch("app.main.close_db"), patch("app.main.load_models"), \
            TestClient(app, raise_server_exceptions=False) as http:
        app.state.limiter.reset()
        yield http, sender, pg_db
    routes.set_caregiver_service(None)


def _h(http, username, password=None):
    r = login(http, username, password)
    assert r.status_code == 200, r.text
    return auth_header(r.json()["token"])


def test_invite_accept_read_revoke_on_postgres(api):
    http, sender, pg_db = api
    patient = _h(http, PATIENT_EMAIL, PATIENT_PASSWORD)
    r = http.post("/patients/me/caregivers", headers=patient, json={"email": CARER.upper()})
    assert r.status_code == 202, r.text
    token = r.json()["invite_link"].split("token=", 1)[1]
    assert http.post("/auth/caregiver-invites/accept", json={"token": token, "password": CARER_PASSWORD}).json()[
        "status"] == "created"
    again = http.post("/auth/caregiver-invites/accept", json={"token": token, "password": CARER_PASSWORD})
    assert again.status_code == 400

    signed_in = login(http, CARER, CARER_PASSWORD).json()
    assert signed_in["role"] == "caregiver" and "mfa_enrolment_required" not in signed_in
    carer = auth_header(signed_in["token"])
    rows = http.get("/patients/me/caregiving", headers=carer).json()["patients"]
    assert [(r["patient_id"], r["first_name"]) for r in rows] == [(P1, "Sentinelname")]

    summary = http.get(f"/patients/{P1}/caregiver-summary", headers=carer)
    assert summary.status_code == 200
    body = summary.json()
    assert body["reminders"] == [{"medication_name": "Metformin", "time": "08:00"},
                                 {"medication_name": "Metformin", "time": "20:00"}]
    adherence = body["adherence"]
    assert adherence["as_of"] == str(date.today() - timedelta(days=1))
    # as_of is yesterday: the 7-day window holds days 1 to 7 (5 of 7 taken: days 3 and 7 missed)
    assert (adherence["rate_7d"], adherence["rate_30d"], adherence["rate_90d"]) == (71.4, 80.0, 69.2)
    assert adherence["by_medication"] == [{"medication_name": "Metformin", "rate_30d": 80.0}]
    # only the approved visit: a pending recommendation is a model suggestion no clinician approved
    assert [(v["visit_type"], v["status"]) for v in body["upcoming_visits"]] == [("primary_care", "approved")]
    for word in SECRET_WORDS + ("trust", "predict", "recommendation_id", "dosage", "Stopped"):
        assert word not in summary.text, word

    for other in (P2, P_DEMO):
        assert http.get(f"/patients/{other}/caregiver-summary", headers=carer).status_code == 403
    assert http.get(f"/patients/{P1}", headers=carer).status_code == 403
    assert http.get(f"/patients/{P1}/reminders", headers=carer).status_code == 403

    [link] = http.get("/patients/me/caregivers", headers=patient).json()["caregivers"]
    assert link["email"] == CARER and link["status"] == "active"
    assert http.post(f"/patients/me/caregivers/{link['id']}/revoke", headers=patient).status_code == 200
    assert http.get(f"/patients/{P1}/caregiver-summary", headers=carer).status_code == 403

    with pg_db.sync.connect() as conn:
        actions = [r[0] for r in conn.execute(text(
            "SELECT action FROM audit_log WHERE action LIKE '%caregiver%' ORDER BY id"))]
        details = " ".join(str(r[0]) for r in conn.execute(text(
            "SELECT details FROM audit_log WHERE action LIKE '%caregiver%'")))
    for action in ("invite_caregiver", "accept_caregiver_invite", "view_caregiver_patients",
                   "view_caregiver_summary", "list_caregivers", "revoke_caregiver"):
        assert action in actions, action
    assert CARER not in details and "Metformin" not in details and "Sentinelname" not in details


def test_demo_caregiver_link_is_written_once_and_a_revoke_sticks(api):
    http, _, pg_db = api
    demo = _h(http, "caregiver1")
    assert [r["patient_id"] for r in http.get("/patients/me/caregiving", headers=demo).json()["patients"]] == [P_DEMO]
    assert http.get(f"/patients/{P_DEMO}/caregiver-summary", headers=demo).status_code == 200
    http.get("/patients/me/caregivers", headers=_h(http, "patient1"))
    with pg_db.sync.connect() as conn:
        [link_id] = [str(r[0]) for r in conn.execute(text("SELECT id FROM caregiver_links"))]
    store = SqlCaregiverStore()
    assert pg_db.run(store.revoke(link_id, datetime.now(UTC), "admin")) is not None
    assert http.get(f"/patients/{P_DEMO}/caregiver-summary", headers=demo).status_code == 403
    assert http.get("/patients/me/caregiving", headers=demo).json()["patients"] == []
    with pg_db.sync.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM caregiver_links")).scalar() == 1


def test_store_accepts_once_and_lookup_reads_the_account(api):
    _, _, pg_db = api
    from app.data.models_caregivers import lookup_caregiver_login
    from app.services.caregivers import LinkRecord

    store = SqlCaregiverStore()
    now = datetime.now(UTC)
    record = LinkRecord(id=str(uuid.uuid4()), patient_id=P2, email=CARER, token_sha256="a" * 64,
                        invited_by="someone", created_at=now, expires_at=now + timedelta(hours=1))
    pg_db.run(store.add(record))
    assert pg_db.run(store.accept(record.id, now, CARER, pwd_ctx.hash(CARER_PASSWORD))) is True
    assert pg_db.run(store.accept(record.id, now, CARER, None)) is False
    found = lookup_caregiver_login(CARER.upper())
    assert found["username"] == CARER and pwd_ctx.verify(CARER_PASSWORD, found["password_hash"])
    assert lookup_caregiver_login("nobody@example.org") is None
    assert pg_db.run(store.is_linked(CARER, P2)) is True
    assert pg_db.run(store.other_login_exists(PATIENT_EMAIL)) is True
    assert pg_db.run(store.other_login_exists(CARER)) is False
    # the address is now a caregiver login: staff invites and patient sign-up treat it as taken
    from app.data.models_staff import SqlStaffDirectory
    from app.data.patient_accounts import SqlPatientAccounts
    assert pg_db.run(SqlStaffDirectory().account_exists(CARER)) is True
    assert pg_db.run(SqlPatientAccounts().is_email_linked(CARER)) is True
    pg_db.init_db()   # the startup schema step again: the new tables are additive and idempotent
    assert pg_db.run(store.is_linked(CARER, P2)) is True
