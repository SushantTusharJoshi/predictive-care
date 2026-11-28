"""PC-F5 approval and oversight routes: the role matrix, care-team scope, reasons, and what each role receives.

The database is mocked. A small care team stands in for care_team: physician and nurse look after P1,
dr.patel and rn.williams after P2, the coordinator after both. R1 is P1's recommendation, R2 is P2's.
"""
import ast
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from starlette.testclient import TestClient

import app.data.database_pg as db
from app.data import portal_store as store
from app.routers import approvals as routes
from app.services import approvals as svc
from app.services import oversight
from tests.conftest import auth_header

P1 = "00000000-0000-0000-0000-0000000000a1"
P2 = "00000000-0000-0000-0000-0000000000a2"
R1 = "00000000-0000-0000-0000-0000000000b1"
R2 = "00000000-0000-0000-0000-0000000000b2"
R3 = "00000000-0000-0000-0000-0000000000b3"   # P1, pending
TEAM = {"physician": {P1}, "dr.patel": {P2}, "nurse": {P1}, "rn.williams": {P2}, "coordinator": {P1, P2}}
PATIENT_OF = {R1: P1, R2: P2, R3: P1}
REASON_TEXT = "patient said no on the phone"
FLAG_NOTE = "please look again at this one"
TOMORROW = (date.today() + timedelta(days=1)).isoformat()
NOW = datetime(2026, 11, 28, 9, 0)
NAMES = ("Ana", "Lopez", "Ben", "Okafor")


def _row(rid, pid, mrn, name, status="pending", p=0.8, **kw):
    return {"recommendation_id": rid, "patient_id": pid, "mrn": mrn, "patient_name": name,
            "prediction_type": "er_visit_30d", "predicted_probability": p, "visit_type": "urgent_clinic",
            "window_start": "2026-11-28", "window_end": "2026-11-30", "status": status,
            "created_at": "2026-11-27T10:00:00", "decided_by": None, "decided_at": None,
            "reason_category": None, "reason": None, "scheduled_for": None, "scheduled_by": None, **kw}


ROWS = [_row(R1, P1, "PC-0000001", "Ana Lopez", status="rejected", decided_by="dr.lee",
             reason_category="patient_preference", reason=REASON_TEXT),
        _row(R2, P2, "PC-0000002", "Ben Okafor", p=0.1)]


@pytest.fixture()
def world(monkeypatch):
    monkeypatch.setattr(db, "care_team_has", AsyncMock(side_effect=lambda u, p: p in TEAM.get(u, set())))
    monkeypatch.setattr(db, "recommendation_patient_id", AsyncMock(side_effect=lambda r: PATIENT_OF.get(r)))

    async def list_queue(statuses, care_team_of=None, visit_type="", prediction_type="", limit=500):
        team = TEAM.get(care_team_of, set()) if care_team_of is not None else {P1, P2}
        return [dict(r) for r in ROWS if r["patient_id"] in team and r["status"] in statuses]

    monkeypatch.setattr(svc, "list_queue", AsyncMock(side_effect=list_queue))
    monkeypatch.setattr(svc, "open_flags_for", AsyncMock(side_effect=lambda ids: {
        R1: {"flag_id": 7, "reason": FLAG_NOTE, "flagged_at": "2026-11-28T08:00:00"}} if R1 in ids else {}))
    monkeypatch.setattr(svc, "get_recommendation", AsyncMock(side_effect=lambda r: {
        R1: {"status": "rejected"}, R2: {"status": "pending"}, R3: {"status": "pending"}}.get(r)))
    monkeypatch.setattr(svc, "resolve_open_flags", AsyncMock(return_value=1))
    monkeypatch.setattr(store, "schedule_visit", AsyncMock(side_effect=lambda r, d, by: {
        "recommendation_id": r, "status": "approved", "visit_date": str(d)}))
    monkeypatch.setattr(svc, "flag_recommendation_id", AsyncMock(side_effect=lambda f: R1 if f == 7 else None))
    monkeypatch.setattr(db, "action_scheduling_recommendation", AsyncMock(
        side_effect=lambda r, a, by, reason, reason_category=None: {"recommendation_id": r, "status": a}))
    monkeypatch.setattr(db, "log_audit", AsyncMock())
    monkeypatch.setattr("app.main.log_audit", AsyncMock())
    # oversight reads the real admin_row over these database rows, which carry names, ids and the text
    db_rows = [{"recommendation_id": R1, "patient_id": P1, "mrn": "PC-0000001", "first_name": "Ana",
                "last_name": "Lopez", "prediction_type": "er_visit_30d", "predicted_probability": 0.8,
                "recommended_visit_type": "urgent_clinic", "status": "rejected", "actioned_by": "dr.lee",
                "actioned_at": NOW, "modification_reason": REASON_TEXT, "reason_category": "patient_preference",
                "created_at": NOW - timedelta(days=5)},
               {"recommendation_id": R2, "patient_id": P2, "mrn": "PC-0000002", "first_name": "Ben",
                "last_name": "Okafor", "prediction_type": "er_visit_30d", "predicted_probability": 0.9,
                "recommended_visit_type": "urgent_clinic", "status": "pending", "created_at": NOW - timedelta(days=4)}]
    monkeypatch.setattr(oversight, "_fetch_recommendations", AsyncMock(
        side_effect=lambda statuses, created_before=None: [dict(r) for r in db_rows if r["status"] in statuses]))
    monkeypatch.setattr(oversight, "_open_flag_ids", AsyncMock(return_value={R1}))
    monkeypatch.setattr(oversight, "_db_now", AsyncMock(return_value=NOW))
    monkeypatch.setattr(oversight, "list_flags", AsyncMock(return_value=[
        {"flag_id": 7, "recommendation_id": R1, "mrn": "PC-0000001", "prediction_type": "er_visit_30d",
         "recommendation_status": "rejected", "flagged_by": "admin", "reason": FLAG_NOTE,
         "created_at": "2026-11-28T08:00:00", "resolved_at": None}]))
    monkeypatch.setattr(oversight, "flag_for_physician_review", AsyncMock(side_effect=lambda r, by, reason: (
        oversight.validate_flag(by, reason) and {"flag_id": 8, "recommendation_id": r, "flagged_by": by,
                                                 "status": "flagged"})))
    monkeypatch.setattr(oversight, "resolve_flag", AsyncMock(return_value={"flag_id": 7, "resolved_at": "x"}))


def _token(client, username):
    resp = client.post("/auth/login", json={"username": username, "password": username})
    assert resp.status_code == 200, username
    return resp.json()["token"]


def _keys(obj) -> set:
    if isinstance(obj, dict):
        return set(obj) | {k for v in obj.values() for k in _keys(v)}
    if isinstance(obj, list):
        return {k for v in obj for k in _keys(v)}
    return set()


# ---------- the role matrix ----------

ACCOUNT_OF = {"physician": "physician", "nurse": "nurse", "coordinator": "coordinator", "admin": "admin",
              "pharmacist": "ph.chen", "patient": "patient1"}
APPROVE = {"action": "rejected", "reason_category": "clinical_judgement", "reason": "seen in clinic today"}
ROUTES = [
    ("GET", "/approvals/queue", None, {"physician", "nurse", "coordinator"}),
    ("POST", f"/approvals/{R3}/decision", {"action": "approved"}, {"physician", "nurse"}),
    ("POST", f"/approvals/{R3}/decision", APPROVE, {"physician", "nurse"}),
    ("POST", f"/schedule/{R3}/action", APPROVE, {"physician", "nurse"}),
    ("POST", f"/schedule/{R1}/visit-date", {"visit_date": TOMORROW}, {"coordinator"}),   # booking, portal.py
    ("POST", "/approvals/flags/7/resolve", None, {"physician"}),
    ("GET", "/oversight", None, {"admin"}),
    ("POST", f"/oversight/{R1}/flag", {"reason": FLAG_NOTE}, {"admin"}),
]


def test_role_matrix(client, world):
    from app.main import app
    raw = TestClient(app, raise_server_exceptions=False)
    tokens = {role: _token(client, u) for role, u in ACCOUNT_OF.items()}
    wrong = []
    for role, token in tokens.items():
        for method, path, body, allowed in ROUTES:
            resp = raw.request(method, path, headers=auth_header(token), json=body)
            ok = resp.status_code == 200
            if ok != (role in allowed) or (role not in allowed and resp.status_code != 403):
                wrong.append((role, method, path, resp.status_code))
    assert not wrong, wrong


@pytest.mark.parametrize("username,rec,status", [
    ("physician", R2, 403), ("nurse", R2, 403), ("dr.patel", R2, 200), ("rn.williams", R2, 200),
    ("dr.patel", R3, 403), ("rn.williams", R3, 403), ("physician", R3, 200), ("nurse", R3, 200),
    ("physician", "00000000-0000-0000-0000-00000000ffff", 403),   # unknown: the same answer as out of team
])
def test_caregivers_decide_on_their_own_care_team_only(client, world, username, rec, status):
    resp = client.post(f"/approvals/{rec}/decision", headers=auth_header(_token(client, username)),
                       json={"action": "approved"})
    assert resp.status_code == status
    if status == 403:
        db.action_scheduling_recommendation.assert_not_awaited()


@pytest.mark.parametrize("username", ["coordinator", "admin"])
def test_coordinator_and_admin_cannot_decide_by_either_route(client, world, username):
    token = _token(client, username)
    for path in (f"/approvals/{R2}/decision", f"/schedule/{R2}/action"):
        assert client.post(path, headers=auth_header(token), json={"action": "approved"}).status_code == 403
    db.action_scheduling_recommendation.assert_not_awaited()


# ---------- reasons ----------

@pytest.mark.parametrize("path", [f"/approvals/{R2}/decision", f"/schedule/{R2}/action"])
@pytest.mark.parametrize("body", [
    {"action": "rejected", "reason": "seen in clinic today"},                              # no category
    {"action": "modified", "reason_category": "other"},                                     # no text
    {"action": "rejected", "reason_category": "because", "reason": "seen in clinic today"},  # unknown category
])
def test_reject_and_modify_need_a_category_and_text(client, world, path, body):
    resp = client.post(path, headers=auth_header(_token(client, "dr.patel")), json=body)
    assert resp.status_code == 422
    db.action_scheduling_recommendation.assert_not_awaited()


def test_decision_records_the_category_and_audits_without_the_text(client, world):
    resp = client.post(f"/approvals/{R2}/decision", headers=auth_header(_token(client, "rn.williams")),
                       json={"action": "modified", "reason_category": "already_scheduled",
                             "reason": "booked with cardiology already"})
    assert resp.status_code == 200
    assert resp.json()["reason_category"] == "already_scheduled"
    db.action_scheduling_recommendation.assert_awaited_once_with(
        R2, "modified", "rn.williams", "booked with cardiology already", reason_category="already_scheduled")
    assert db.log_audit.await_count == 1
    args, kw = db.log_audit.await_args
    assert args[:3] == ("rn.williams", "nurse", "decide_recommendation") and kw["patient_id"] == P2
    assert kw["details"]["reason_category"] == "already_scheduled"
    assert "cardiology" not in repr(db.log_audit.await_args)


def test_a_decided_recommendation_is_not_decided_again(client, world):
    resp = client.post(f"/approvals/{R1}/decision", headers=auth_header(_token(client, "nurse")),
                       json={"action": "approved"})
    assert resp.status_code == 409


def test_physician_re_decides_a_flagged_recommendation_and_the_flag_closes(client, world):
    resp = client.post(f"/approvals/{R1}/decision", headers=auth_header(_token(client, "physician")),
                       json={"action": "approved"})
    assert resp.status_code == 200 and resp.json()["resolved_flags"] == 1
    svc.resolve_open_flags.assert_awaited_once_with(R1)


# ---------- what each role receives from the queue ----------

def test_physician_sees_risk_reason_and_flags_first(client, world):
    body = client.get("/approvals/queue?status=all", headers=auth_header(_token(client, "physician"))).json()
    assert svc.list_queue.await_args.kwargs["care_team_of"] == "physician"
    assert [i["recommendation_id"] for i in body["items"]] == [R1]          # care team: P1 only
    item = body["items"][0]
    assert item["risk_band"] == "high" and item["predicted_probability"] == 0.8 and item["threshold"] == 0.5
    assert item["reason"] == REASON_TEXT and item["flag"]["reason"] == FLAG_NOTE
    assert body["flags_visible"] and body["flagged_count"] == 1 and body["can_decide"] and not body["can_schedule"]
    assert body["reason_categories"] == list(oversight.REASON_CATEGORIES)


def test_physician_flagged_view_spans_every_status(client, world):
    body = client.get("/approvals/queue?flagged=true", headers=auth_header(_token(client, "physician"))).json()
    assert [i["recommendation_id"] for i in body["items"]] == [R1]
    assert set(svc.list_queue.await_args.args[0]) == set(svc.STATUSES)


def test_nurse_sees_clinical_fields_but_no_flags(client, world):
    token = _token(client, "nurse")
    body = client.get("/approvals/queue?status=all", headers=auth_header(token)).json()
    assert body["items"][0]["reason"] == REASON_TEXT and "risk_band" in body["items"][0]
    assert "flag" not in body["items"][0] and not body["flags_visible"]
    assert client.get("/approvals/queue?flagged=true", headers=auth_header(token)).status_code == 403


def test_coordinator_queue_has_no_clinical_details(client, world):
    token = _token(client, "coordinator")
    body = client.get("/approvals/queue?status=all", headers=auth_header(token)).json()
    assert {i["patient_name"] for i in body["items"]} == {"Ana Lopez", "Ben Okafor"}
    clinical = {"prediction_type", "predicted_probability", "risk_band", "threshold", "reason", "flag",
                "drivers", "top_features"}
    assert not clinical & _keys(body["items"])
    assert REASON_TEXT not in json.dumps(body) and "er_visit_30d" not in json.dumps(body)
    assert body["items"][0]["reason_category"] == "patient_preference"
    assert body["clinical"] is False and body["can_decide"] is False and body["can_schedule"] is True
    for q in ("risk_band=high", "prediction_type=er_visit_30d", "flagged=true"):
        assert client.get(f"/approvals/queue?{q}", headers=auth_header(token)).status_code == 403


def test_queue_filters(client, world):
    token = _token(client, "dr.patel")
    client.get("/approvals/queue?status=decided&visit_type=urgent_clinic&prediction_type=er_visit_30d",
               headers=auth_header(token))
    args, kw = svc.list_queue.await_args
    assert set(args[0]) == {"approved", "modified", "rejected"}
    assert kw["visit_type"] == "urgent_clinic" and kw["prediction_type"] == "er_visit_30d"
    assert client.get("/approvals/queue?risk_band=high", headers=auth_header(token)).json()["items"] == []
    low = client.get("/approvals/queue?risk_band=low", headers=auth_header(token)).json()["items"]
    assert [i["recommendation_id"] for i in low] == [R2]
    assert client.get("/approvals/queue?visit_type=spa_day", headers=auth_header(token)).status_code == 422
    assert client.get("/approvals/queue?risk_band=extreme", headers=auth_header(token)).status_code == 422


# ---------- coordinator scheduling ----------

def test_queue_shows_the_coordinators_booking(client, monkeypatch, world):
    monkeypatch.setitem(ROWS[0], "scheduled_for", "2026-12-02")
    monkeypatch.setitem(ROWS[0], "scheduled_by", "coordinator")
    body = client.get("/approvals/queue?status=all", headers=auth_header(_token(client, "coordinator"))).json()
    booked = [i for i in body["items"] if i["recommendation_id"] == R1][0]
    assert (booked["scheduled_for"], booked["scheduled_by"]) == ("2026-12-02", "coordinator")


def test_booking_is_care_team_scoped(client, monkeypatch, world):
    monkeypatch.setitem(TEAM, "coordinator", {P1})
    resp = client.post(f"/schedule/{R2}/visit-date", headers=auth_header(_token(client, "coordinator")),
                       json={"visit_date": TOMORROW})
    assert resp.status_code == 403
    store.schedule_visit.assert_not_awaited()


# ---------- admin oversight ----------

ADMIN_FORBIDDEN = {"patient_id", "first_name", "last_name", "name", "patient_name", "date_of_birth", "email",
                   "phone", "reason_text", "modification_reason"}


def test_oversight_is_deidentified_and_has_no_reason_text(client, world):
    body = client.get("/oversight", headers=auth_header(_token(client, "admin"))).json()
    assert [r["recommendation_id"] for r in body["against_model"]] == [R1]
    assert [r["mrn"] for r in body["overdue"]] == ["PC-0000002"] and body["overdue"][0]["days_pending"] == 4.0
    assert body["against_model"][0]["reason_category"] == "patient_preference"
    assert body["against_model"][0]["flagged_for_review"] is True
    rows = body["against_model"] + body["overdue"]
    assert not (ADMIN_FORBIDDEN | {"reason"}) & _keys(rows)
    assert not ADMIN_FORBIDDEN & _keys(body)
    text = json.dumps(body)
    for value in (REASON_TEXT, P1, P2, *NAMES):
        assert value not in text
    assert body["flags"][0]["mrn"] == "PC-0000001" and body["can_flag"] is True
    assert db.log_audit.await_args.args[2] == "view_oversight"


def test_admin_flags_for_physician_review(client, world):
    token = _token(client, "admin")
    resp = client.post(f"/oversight/{R1}/flag", headers=auth_header(token), json={"reason": FLAG_NOTE})
    assert resp.status_code == 200 and resp.json()["status"] == "flagged"
    assert db.log_audit.await_args.args[2] == "flag_for_physician_review"
    assert FLAG_NOTE not in repr(db.log_audit.await_args)
    assert client.post(f"/oversight/{R1}/flag", headers=auth_header(token), json={"reason": "x"}).status_code == 422


def test_admin_never_reads_the_queue(client, world):
    token = _token(client, "admin")
    assert client.get("/approvals/queue", headers=auth_header(token)).status_code == 403
    svc.list_queue.assert_not_awaited()


def test_resolve_flag_needs_the_patients_physician(client, world):
    assert client.post("/approvals/flags/7/resolve", headers=auth_header(_token(client, "dr.patel"))).status_code == 403
    assert client.post("/approvals/flags/99/resolve", headers=auth_header(_token(client, "physician"))).status_code == 403
    assert client.post("/approvals/flags/7/resolve", headers=auth_header(_token(client, "physician"))).status_code == 200


# ---------- audit ----------

ROUTER = Path(routes.__file__)


def test_every_router_route_writes_an_audit_row():
    tree = ast.parse(ROUTER.read_text())
    missing = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.AsyncFunctionDef):
            continue
        is_route = any(isinstance(d, ast.Call) and getattr(d.func, "attr", "") in {"get", "post", "put", "delete"}
                       for d in node.decorator_list)
        calls = {getattr(n.func, "id", None) for n in ast.walk(node) if isinstance(n, ast.Call)}
        if is_route and "_audit" not in calls:
            missing.append(node.name)
    assert not missing, missing


def test_refused_calls_are_audited_by_the_middleware(client, world):
    import app.main as m
    client.post(f"/approvals/{R2}/decision", headers=auth_header(_token(client, "coordinator")),
                json={"action": "approved"})
    assert m.log_audit.await_args.args[2] == "access_denied"
    assert m.log_audit.await_args.args[3] == "/approvals/{rec_id}/decision"
