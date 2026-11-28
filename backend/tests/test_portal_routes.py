"""Portal routes (app/routers/portal.py): refill flags, the coordinator's contact list, booking visit dates.

The database is mocked: the portal_store functions are replaced per test, and the care-team lookups come from
conftest (every staff account on every care team, recommendations belong to patient ...001).
"""
import ast
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.data import portal_store as store
from tests.conftest import auth_header

PID = "00000000-0000-0000-0000-000000000001"
REC = "00000000-0000-0000-0000-0000000000e1"
ROUTER = Path(__file__).resolve().parents[1] / "app" / "routers" / "portal.py"


def _login(client, username: str) -> dict:
    return auth_header(client.post("/auth/login", json={"username": username, "password": username}).json()["token"])


def test_every_portal_route_logs_its_success():
    """Same static rule as tests/test_audit_coverage.py, for the router module."""
    tree = ast.parse(ROUTER.read_text())
    routes = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.AsyncFunctionDef):
            continue
        for dec in node.decorator_list:
            if isinstance(dec, ast.Call) and getattr(dec.func.value, "id", None) == "router":
                path = dec.args[0].value
                routes.append(path)
                assert path.startswith(("/patients", "/schedule")), f"{path} is outside the audited paths"
                assert any(isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "log_audit"
                           for n in ast.walk(node)), f"{path} does not call log_audit"
    assert len(routes) == 3


# ---------- refill flags ----------

def test_pharmacist_flags_a_refill_and_the_note_stays_out_of_the_audit(client):
    flag = {"flag_id": 7, "medication_name": "metformin", "issue": "late_refill", "status": "open"}
    with patch.object(store, "patient_has_medication", new=AsyncMock(return_value=True)), \
            patch.object(store, "create_refill_flag", new=AsyncMock(return_value=flag)) as create, \
            patch("app.data.database_pg.log_audit", new=AsyncMock()) as audit:
        resp = client.post(f"/patients/{PID}/refill-flags", headers=_login(client, "pharmacist"),
                           json={"medication_name": "metformin", "issue": "late_refill", "note": "called twice"})
    assert resp.status_code == 201
    assert resp.json() == flag
    create.assert_awaited_once_with(PID, "metformin", "late_refill", "called twice", "pharmacist")
    assert audit.await_args.args[:3] == ("pharmacist", "pharmacist", "flag_refill")
    assert audit.await_args.kwargs["details"] == {"issue": "late_refill"}
    assert "called twice" not in repr(audit.await_args)


@pytest.mark.parametrize("username", ["nurse", "physician", "coordinator", "admin", "patient1"])
def test_only_the_pharmacist_flags_refills(client, username):
    with patch.object(store, "create_refill_flag", new=AsyncMock()) as create:
        resp = client.post(f"/patients/{PID}/refill-flags", headers=_login(client, username),
                           json={"medication_name": "metformin", "issue": "late_refill"})
    assert resp.status_code == 403
    create.assert_not_awaited()


def test_refill_flag_for_a_medication_the_patient_does_not_take_is_rejected(client):
    with patch.object(store, "patient_has_medication", new=AsyncMock(return_value=False)), \
            patch.object(store, "create_refill_flag", new=AsyncMock()) as create:
        resp = client.post(f"/patients/{PID}/refill-flags", headers=_login(client, "pharmacist"),
                           json={"medication_name": "not-a-drug", "issue": "other"})
    assert resp.status_code == 422
    create.assert_not_awaited()


def test_refill_flag_issue_is_a_fixed_code(client):
    resp = client.post(f"/patients/{PID}/refill-flags", headers=_login(client, "pharmacist"),
                       json={"medication_name": "metformin", "issue": "anything"})
    assert resp.status_code == 422


# ---------- coordinator contact list ----------

def _contact_row():
    return {"patient_id": PID, "mrn": "PC-0000001", "first_name": "Ana", "last_name": "Lee", "age": 60,
            "gender": "F", "address_city": "Boston", "address_state": "MA", "address_zip": "02110",
            "email": "patient1@example.test",
            "upcoming_visits": [{"recommendation_id": REC, "status": "approved", "visit_date": None}],
            # a clinical field that must never reach the coordinator even if a query returned it
            "diagnoses": [{"condition": "diabetes"}]}


def test_coordinator_sees_name_contact_and_visits_only(client):
    with patch.object(store, "care_team_contacts", new=AsyncMock(return_value=[_contact_row()])) as q, \
            patch("app.data.database_pg.log_audit", new=AsyncMock()) as audit:
        resp = client.get("/schedule/care-team", headers=_login(client, "coordinator"))
    assert resp.status_code == 200
    q.assert_awaited_once_with(care_team_of="coordinator")
    row = resp.json()["patients"][0]
    assert row["email"] == "patient1@example.test" and row["first_name"] == "Ana"
    assert row["upcoming_visits"][0]["recommendation_id"] == REC
    assert "diagnoses" not in row
    assert audit.await_args.args[2] == "view_care_team_contacts"


@pytest.mark.parametrize("username", ["nurse", "physician", "pharmacist", "admin", "patient1"])
def test_contact_list_is_coordinator_only(client, username):
    with patch.object(store, "care_team_contacts", new=AsyncMock(return_value=[])) as q:
        resp = client.get("/schedule/care-team", headers=_login(client, username))
    assert resp.status_code == 403
    q.assert_not_awaited()


# ---------- booking visit dates ----------

def test_coordinator_books_an_approved_visit(client):
    result = {"recommendation_id": REC, "status": "approved", "visit_date": "2026-12-03"}
    with patch.object(store, "schedule_visit", new=AsyncMock(return_value=result)) as book, \
            patch("app.data.database_pg.log_audit", new=AsyncMock()) as audit:
        resp = client.post(f"/schedule/{REC}/visit-date", headers=_login(client, "coordinator"),
                           json={"visit_date": "2026-12-03"})
    assert resp.status_code == 200
    assert resp.json() == result
    assert str(book.await_args.args[1]) == "2026-12-03"
    assert audit.await_args.args[2] == "schedule_visit"
    assert audit.await_args.kwargs["patient_id"] == PID


def test_pending_recommendation_cannot_be_booked(client):
    with patch.object(store, "schedule_visit", new=AsyncMock(side_effect=store.NotSchedulable())):
        resp = client.post(f"/schedule/{REC}/visit-date", headers=_login(client, "coordinator"),
                           json={"visit_date": "2026-12-03"})
    assert resp.status_code == 409


@pytest.mark.parametrize("username", ["nurse", "physician", "pharmacist", "admin", "patient1"])
def test_only_the_coordinator_books_visits(client, username):
    with patch.object(store, "schedule_visit", new=AsyncMock()) as book:
        resp = client.post(f"/schedule/{REC}/visit-date", headers=_login(client, username),
                           json={"visit_date": "2026-12-03"})
    assert resp.status_code == 403
    book.assert_not_awaited()


def test_coordinator_outside_the_care_team_gets_403(client, monkeypatch):
    import app.data.database_pg as db
    monkeypatch.setattr(db, "care_team_has", AsyncMock(return_value=False))
    with patch.object(store, "schedule_visit", new=AsyncMock()) as book:
        resp = client.post(f"/schedule/{REC}/visit-date", headers=_login(client, "coordinator"),
                           json={"visit_date": "2026-12-03"})
    assert resp.status_code == 403
    book.assert_not_awaited()
