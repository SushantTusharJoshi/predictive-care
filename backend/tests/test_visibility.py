"""PC-R1 role and visibility matrix: which routes each role may call, which patients, and which fields.

The database is mocked; a small in-memory care team stands in for the care_team and patient_accounts tables.
"""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from starlette.testclient import TestClient

import app.data.database_pg as db
from app.services import visibility as vis
from app.services.auth import ROLE_PERMISSIONS, roles_with
from tests.conftest import auth_header

P1 = "00000000-0000-0000-0000-0000000000a1"
P2 = "00000000-0000-0000-0000-0000000000a2"
MRN = {P1: "PC-0000001", P2: "PC-0000002"}
TEAM = {"physician": {P1}, "dr.patel": {P2}, "nurse": {P1}, "rn.williams": {P2}, "coordinator": {P1, P2}}
ACCOUNTS = {"patient1": P1, "patient2": P2}

# Identifiers and free text the admin must never receive, anywhere in a response
ADMIN_FORBIDDEN = {"patient_id", "first_name", "last_name", "name", "patient_name", "date_of_birth",
                   "address_city", "address_state", "address_zip", "phone", "email", "notes", "chief_complaint",
                   "diagnoses", "patient_id_accessed"}
CLINICAL = {"diagnoses", "labs", "vitals", "encounters", "predictions", "trust_scores", "risk_scores"}


def _detail(pid):
    return {
        "patient_id": pid, "mrn": MRN[pid], "email": "patient1@example.test" if pid == P1 else None,
        "first_name": "Ana", "last_name": "Lopez", "date_of_birth": "1960-02-03",
        "address_city": "Austin", "address_state": "TX", "address_zip": "78701",
        "age": 66, "gender": "F", "race": "white", "ethnicity": "hispanic", "insurance_type": "medicare",
        "bmi": 31.2, "smoker": False, "n_sdoh_risks": 1, "sdoh_risk_factors": ["food"],
        "adherence_archetype": "poor",
        "diagnoses": [{"condition": "diabetes_type2"}], "medications": [{"medication_name": "Metformin"}],
        "adherence_summary": [{"medication_name": "Metformin", "adherence_pct": 60}],
        "recent_adherence": [], "labs": [{"test_name": "HbA1c"}], "vitals": [{"systolic_bp": 140}],
        "encounters": [{"encounter_type": "er", "chief_complaint": "chest pain"}], "trust_scores": [],
    }


def _row(pid):
    return {"patient_id": pid, "mrn": MRN[pid], "first_name": "Ana", "last_name": "Lopez", "age": 66,
            "gender": "F", "race": "white", "bmi": 31.2, "insurance_type": "medicare",
            "adherence_archetype": "poor", "n_sdoh_risks": 1}


PENDING = [{"recommendation_id": "r1", "patient_id": P1, "mrn": MRN[P1], "patient_name": "Ana Lopez",
            "prediction_type": "er_visit_30d", "predicted_probability": 0.8, "visit_type": "follow_up",
            "window_start": "2026-12-01", "window_end": "2026-12-12", "created_at": "2026-11-27",
            "status": "pending"}]


@pytest.fixture()
def world(monkeypatch):
    """Care team, accounts and MRNs as the database would answer them."""
    monkeypatch.setattr(db, "care_team_has", AsyncMock(side_effect=lambda u, p: p in TEAM.get(u, set())))
    monkeypatch.setattr(db, "account_patient_id", AsyncMock(side_effect=lambda u: ACCOUNTS.get(u)))
    monkeypatch.setattr(db, "patient_id_for_mrn", AsyncMock(
        side_effect=lambda m: {v: k for k, v in MRN.items()}.get(m.upper())))
    monkeypatch.setattr(db, "recommendation_patient_id", AsyncMock(return_value=P1))
    monkeypatch.setattr("app.main.patient_mrn", AsyncMock(side_effect=lambda p: MRN.get(p)))
    monkeypatch.setattr("app.main.get_patient_detail", AsyncMock(side_effect=lambda p: _detail(p) if p in MRN else None))
    monkeypatch.setattr("app.main.get_upcoming_visits", AsyncMock(return_value=[{"visit_type": "follow_up"}]))
    monkeypatch.setattr("app.main.get_patient_refills", AsyncMock(return_value=[{"medication_name": "Metformin"}]))
    monkeypatch.setattr("app.main.search_patients", AsyncMock(return_value={
        "patients": [_row(P1), _row(P2)], "total": 2, "page": 1, "page_size": 50, "total_pages": 1}))
    monkeypatch.setattr("app.main.list_pending_recommendations", AsyncMock(return_value=PENDING))
    monkeypatch.setattr("app.main.log_audit", AsyncMock())
    for name in ("get_medication_reminders", "check_missed_doses", "get_patient_reminder_schedule",
                 "compute_all_trust_scores", "get_longitudinal_analysis", "record_patient_response",
                 "log_hitl_action", "get_dashboard_stats", "get_audit_log",
                 "get_medication_inventory", "create_scheduling_recommendation"):
        monkeypatch.setattr(f"app.main.{name}", AsyncMock(return_value={} if "dashboard" in name else []))
    monkeypatch.setattr("app.main.get_patient_features", AsyncMock(return_value=None))
    monkeypatch.setattr("app.main.get_patient_feature_status", AsyncMock(return_value=(None, None)))


def _token(client, username):
    resp = client.post("/auth/login", json={"username": username, "password": username})
    assert resp.status_code == 200, username
    return resp.json()["token"]


def _keys(obj) -> set:
    """Every dict key anywhere in a JSON value."""
    if isinstance(obj, dict):
        return set(obj) | {k for v in obj.values() for k in _keys(v)}
    if isinstance(obj, list):
        return {k for v in obj for k in _keys(v)}
    return set()


# ---------- permissions ----------

def test_permission_table():
    assert roles_with("approve_recommendations") == ["physician", "nurse"]
    assert roles_with("override_predictions") == ["physician"]
    assert roles_with("record_responses") == ["physician", "nurse", "patient"]
    assert set(roles_with("create_recommendations")) == {"physician", "coordinator"}
    assert roles_with("flag_decisions") == ["admin"]
    assert roles_with("view_inventory") == ["pharmacist"] and roles_with("flag_refills") == ["pharmacist"]
    assert roles_with("schedule_visits") == ["coordinator"]
    assert roles_with("view_own_record") == ["patient"]
    assert roles_with("view_audit") == ["admin"]
    assert not {"approve_recommendations", "override_predictions"} & set(ROLE_PERMISSIONS["admin"])


# ---------- routes per role ----------

R = "{ref}"
STAFF = {"admin", "physician", "nurse", "coordinator", "pharmacist"}
MEDS = {"physician", "nurse", "pharmacist", "patient"}
ROUTES = [
    ("GET", "/patients", None, STAFF),
    ("GET", "/search?q=ana", None, {"physician", "nurse", "coordinator", "pharmacist"}),
    ("GET", f"/patients/{R}", None, STAFF | {"patient"}),
    ("GET", "/patients/me", None, {"patient"}),
    ("POST", f"/predict/{R}", None, {"admin", "physician"}),
    ("GET", f"/patients/{R}/reminder-schedule", None, MEDS),
    ("GET", f"/patients/{R}/reminders", None, MEDS),
    ("GET", f"/patients/{R}/missed-doses", None, MEDS),
    ("GET", f"/patients/{R}/adherence-trend", None, MEDS),
    ("GET", f"/patients/{R}/trust-scores", None, {"physician"}),
    ("GET", f"/patients/{R}/similar", None, {"physician"}),
    ("GET", f"/patients/{R}/longitudinal", None, {"physician"}),
    ("GET", f"/patients/{R}/shap-narrative/er_visit_30d", None, {"physician"}),
    ("POST", f"/patients/{R}/respond", {"medication_name": "Metformin", "response": "YES"},
     {"physician", "nurse", "patient"}),
    ("POST", f"/patients/{R}/schedule-recommendation", None, {"physician", "coordinator"}),
    ("POST", f"/patients/{R}/feedback", {"prediction_type": "er_visit_30d", "rating": "agree"}, {"physician"}),
    ("POST", f"/patients/{R}/override", {"prediction_type": "er_visit_30d", "original_value": 0.8,
                                        "overridden_value": 0.2, "reason": "x"}, {"physician"}),
    ("GET", "/schedule/pending", None, {"admin", "physician", "nurse", "coordinator"}),
    ("POST", "/schedule/00000000-0000-0000-0000-000000000009/action", {"action": "approved"},
     {"physician", "nurse"}),
    ("GET", "/stats", None, STAFF),
    ("GET", "/audit", None, {"admin"}),
    ("GET", "/pharmacy/inventory", None, {"pharmacist"}),
]
ACCOUNT_OF = {"admin": "admin", "physician": "physician", "nurse": "nurse", "coordinator": "coordinator",
              "pharmacist": "ph.chen", "patient": "patient1"}


def test_route_matrix(client, world):
    from app.main import app
    raw = TestClient(app, raise_server_exceptions=False)
    tokens = {role: _token(client, u) for role, u in ACCOUNT_OF.items()}
    wrong = []
    for role, token in tokens.items():
        ref = MRN[P1] if role == "admin" else P1
        for method, path, body, allowed in ROUTES:
            resp = raw.request(method, path.replace(R, ref), headers=auth_header(token), json=body)
            if (resp.status_code == 403) != (role not in allowed):
                wrong.append((role, method, path, resp.status_code))
    assert not wrong, wrong


# ---------- which patients ----------

@pytest.mark.parametrize("username,pid,status", [
    ("physician", P1, 200), ("physician", P2, 403), ("dr.patel", P2, 200), ("dr.patel", P1, 403),
    ("nurse", P1, 200), ("nurse", P2, 403), ("rn.williams", P2, 200), ("rn.williams", P1, 403),
    ("coordinator", P1, 200), ("coordinator", P2, 200),
    ("pharmacist", P1, 200), ("ph.chen", P2, 200),
    ("patient1", P1, 200), ("patient1", P2, 403), ("patient2", P1, 403),
    ("physician", "00000000-0000-0000-0000-00000000ffff", 403),   # unknown patient: same answer as out of team
])
def test_patient_scope(client, world, username, pid, status):
    resp = client.get(f"/patients/{pid}", headers=auth_header(_token(client, username)))
    assert resp.status_code == status


def test_caregiver_lists_only_their_care_team(client, world):
    import app.main as m
    client.get("/patients", headers=auth_header(_token(client, "dr.patel")))
    assert m.search_patients.await_args.kwargs["care_team_of"] == "dr.patel"
    client.get("/schedule/pending", headers=auth_header(_token(client, "rn.williams")))
    assert m.list_pending_recommendations.await_args.kwargs["care_team_of"] == "rn.williams"
    client.get("/patients", headers=auth_header(_token(client, "ph.chen")))
    assert "care_team_of" not in m.search_patients.await_args.kwargs   # pharmacy is shared


def test_patient_cannot_act_for_another_patient(client, world):
    token = _token(client, "patient1")
    body = {"medication_name": "Metformin", "response": "YES"}
    assert client.post(f"/patients/{P1}/respond", headers=auth_header(token), json=body).status_code == 200
    assert client.post(f"/patients/{P2}/respond", headers=auth_header(token), json=body).status_code == 403
    me = client.get("/patients/me", headers=auth_header(token)).json()
    assert me["patient_id"] == P1 and me["mrn"] == MRN[P1]
    assert {"medications", "adherence_summary", "upcoming_visits"} <= set(me)
    assert not CLINICAL & set(me)


def test_denied_attempt_is_audited(client, world):
    import app.main as m
    resp = client.get(f"/patients/{P1}", headers=auth_header(_token(client, "dr.patel")))
    assert resp.status_code == 403
    username, role, action, _ = m.log_audit.await_args.args
    assert (username, role, action) == ("dr.patel", "physician", "access_denied")
    assert m.log_audit.await_args.kwargs["patient_id"] == P1


# ---------- which fields ----------

def _record(client, username, ref=P1):
    resp = client.get(f"/patients/{ref}", headers=auth_header(_token(client, username)))
    assert resp.status_code == 200
    return resp.json()


def test_caregivers_see_the_full_record(client, world):
    for username in ("physician", "nurse"):
        rec = _record(client, username)
        assert {"first_name", "date_of_birth", "email", "diagnoses", "labs", "vitals", "encounters",
                "medications", "refills", "upcoming_visits"} <= set(rec), username


def test_coordinator_sees_contact_and_scheduling_only(client, world):
    rec = _record(client, "coordinator")
    assert {"mrn", "first_name", "last_name", "address_city", "email", "upcoming_visits"} <= set(rec)
    assert not (CLINICAL | {"medications", "adherence_summary", "refills", "adherence_archetype"}) & _keys(rec)
    queue = client.get("/schedule/pending", headers=auth_header(_token(client, "coordinator"))).json()
    assert queue["recommendations"][0]["patient_name"] == "Ana Lopez"
    assert not {"prediction_type", "predicted_probability"} & set(queue["recommendations"][0])
    assert queue["can_approve"] is False


def test_pharmacist_sees_medications_not_clinical(client, world):
    rec = _record(client, "ph.chen", P2)
    assert {"medications", "adherence_summary", "refills"} <= set(rec)
    assert not (CLINICAL | {"email", "address_city", "notes"}) & _keys(rec)


def test_admin_detail_is_deidentified(client, world):
    token = _token(client, "admin")
    rec = client.get(f"/patients/{MRN[P1]}", headers=auth_header(token)).json()
    assert rec["mrn"] == MRN[P1] and rec["visibility"] == "deidentified"
    assert not ADMIN_FORBIDDEN & _keys(rec)
    assert P1 not in json.dumps(rec) and "Lopez" not in json.dumps(rec)
    # the internal UUID is not a way in for the admin
    assert client.get(f"/patients/{P1}", headers=auth_header(token)).status_code == 403


def test_admin_list_queue_and_prediction_are_deidentified(client, world):
    import app.main as m
    token = _token(client, "admin")
    rows = client.get("/patients", headers=auth_header(token)).json()["patients"]
    assert [r["mrn"] for r in rows] == [MRN[P1], MRN[P2]]
    assert not ADMIN_FORBIDDEN & _keys(rows)
    assert client.get("/patients?q=lopez", headers=auth_header(token)).status_code == 403
    assert client.get("/patients?q=PC-0000001", headers=auth_header(token)).status_code == 200
    assert m.search_patients.await_args.args[4] == "age"   # never ordered by name
    queue = client.get("/schedule/pending", headers=auth_header(token)).json()["recommendations"]
    assert queue[0]["mrn"] == MRN[P1] and not ADMIN_FORBIDDEN & _keys(queue)
    with patch.dict(m.MODELS, {"er_visit_30d": {"model": object()}}), \
            patch("app.main.get_patient_feature_status", new=AsyncMock(return_value=({"age": 66}, None))), \
            patch("app.main._predict_with_shap", return_value={"er_visit_30d": {
                "probability": 0.7, "top_features": [{"feature": "avg_sbp", "value": 150}]}}):
        pred = client.post(f"/predict/{MRN[P1]}", headers=auth_header(token)).json()
    assert pred["mrn"] == MRN[P1] and pred["predictions"]["er_visit_30d"] == {"probability": 0.7}
    assert not ADMIN_FORBIDDEN & _keys(pred)


def test_admin_audit_view_shows_mrn_only():
    from datetime import datetime
    event = SimpleNamespace(timestamp=datetime(2026, 11, 28), username="patient1", role="patient",
                            action="view_patient", resource=P1, patient_id_accessed=P1,
                            details={"outcome": "allowed", "note": "free text from somewhere"})
    row = db.audit_row(event, MRN[P1], MRN[P1])
    assert row["patient_mrn"] == MRN[P1] and row["resource"] == MRN[P1]
    assert row["username"] == f"patient {MRN[P1]}" and row["details"] == {"outcome": "allowed"}
    assert not ADMIN_FORBIDDEN & set(row) and P1 not in json.dumps(row)


def test_similar_patients_carry_no_identifier():
    rows = vis.redact_similar([{"patient_id": P2, "name": "Ana Lopez", "age": 60, "similarity_score": 90.0}])
    assert rows == [{"age": 60, "similarity_score": 90.0}]


def test_unclassified_fields_are_dropped_for_limited_views():
    rec = {"patient_id": P1, "mrn": MRN[P1], "first_name": "Ana", "new_secret_column": "x"}
    for role in ("admin", "coordinator", "pharmacist", "patient"):
        assert "new_secret_column" not in vis.redact_record(rec, role), role
    assert "new_secret_column" in vis.redact_record(rec, "physician")
    assert vis.redact_record(rec, "machine") == {"visibility": "none"}


def test_whoami_describes_the_policy(client):
    body = client.get("/auth/me", headers=auth_header(_token(client, "admin"))).json()
    assert body["visibility"]["deidentified"] is True and "flag_decisions" in body["permissions"]
    assert "approve_recommendations" not in body["permissions"]
