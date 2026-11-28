"""Email sign-up end to end through the real app: start, verify, complete, log in as the patient, /patients/me.

The database is mocked as in the other API tests: the verification store, the patient directory and the
patient_accounts table are in-memory stand-ins (tests/onboarding_fakes.py), plugged in where the app reads
them. Everything else is the production path: main.py's router, the console sender, bcrypt, auth.authenticate,
the JWT, visibility and the /patients/me route.
"""
from unittest.mock import AsyncMock

import pytest

import app.data.database_pg as _db_mod
from app.routers import onboarding as routes
from app.services import auth
from app.services.email_sender import ConsoleEmailSender
from app.services.onboarding import OnboardingService
from tests.conftest import auth_header
from tests.onboarding_fakes import (
    SYNTHETIC_PATIENTS,
    InMemoryPatientAccounts,
    InMemoryPatientDirectory,
    InMemoryVerificationStore,
)

EMAIL = "New.Patient@Example.org"
NORMAL = EMAIL.lower()
PASSWORD = "a-long-demo-password"
LINKED = "00000000-0000-4000-8000-000000000001"  # lowest unclaimed patient id in SYNTHETIC_PATIENTS


def _detail(patient_id: str) -> dict | None:
    mrn = {p.patient_id: p.mrn for p in SYNTHETIC_PATIENTS}.get(patient_id)
    if mrn is None:
        return None
    return {"patient_id": patient_id, "mrn": mrn, "first_name": "Synthetic", "last_name": "Patient",
            "medications": [], "adherence": [], "diagnoses": [{"code": "E11"}], "labs": []}


@pytest.fixture()
def flow(client, monkeypatch):
    accounts = InMemoryPatientAccounts()
    service = OnboardingService(store=InMemoryVerificationStore(), patients=InMemoryPatientDirectory(),
                                accounts=accounts, sender=ConsoleEmailSender(),
                                verify_url="https://predictive-care.vercel.app/signup/verify")
    routes.set_onboarding_service(service)
    auth.set_account_lookup(accounts.lookup_login)
    monkeypatch.setattr(_db_mod, "account_patient_id", AsyncMock(side_effect=accounts.account_patient_id))
    monkeypatch.setattr("app.main.get_patient_detail", AsyncMock(side_effect=_detail))
    monkeypatch.setattr("app.main.log_audit", AsyncMock())
    yield client, accounts
    routes.set_onboarding_service(None)
    auth.set_account_lookup(None)


def _sign_up(c, email=EMAIL, password=PASSWORD):
    r = c.post("/onboarding/start", json={"email": email})
    assert r.status_code == 202, r.text
    link = r.json()["verification_link"]
    assert link.startswith("https://predictive-care.vercel.app/signup/verify?token=")
    token = link.split("token=", 1)[1]
    assert c.get("/onboarding/verify", params={"token": token}).json()["status"] == "verified"
    return c.post("/onboarding/complete", json={"token": token, "password": password})


def test_startup_wires_the_router_and_service(client):
    # The client fixture ran the real lifespan: the routes answer instead of 503.
    r = client.post("/onboarding/start", json={"email": "not-an-email"})
    assert r.status_code == 422
    assert routes._service is not None


def test_sign_up_then_log_in_as_the_linked_patient(flow):
    c, accounts = flow
    done = _sign_up(c)
    assert done.status_code == 200 and done.json()["status"] == "linked"
    assert done.json()["mrn"] == "PC-0000001" and done.json()["username"] == NORMAL
    assert accounts.by_email == {NORMAL: LINKED}

    login = c.post("/auth/login", json={"username": done.json()["username"], "password": PASSWORD})
    assert login.status_code == 200, login.text
    body = login.json()
    assert body["role"] == "patient" and body["username"] == NORMAL and body["demo"] is False

    me = c.get("/patients/me", headers=auth_header(body["token"]))
    assert me.status_code == 200, me.text
    assert me.json()["mrn"] == "PC-0000001"
    assert "diagnoses" not in me.json()  # the patient view, not the clinical one

    whoami = c.get("/auth/me", headers=auth_header(body["token"])).json()
    assert whoami["role"] == "patient" and whoami["visibility"]["scope"] == "self"


def test_wrong_password_and_unknown_email_are_refused(flow):
    c, _ = flow
    _sign_up(c)
    assert c.post("/auth/login", json={"username": EMAIL, "password": "wrong-password"}).status_code == 401
    assert c.post("/auth/login", json={"username": "nobody@example.org", "password": PASSWORD}).status_code == 401


def test_duplicate_email_gets_the_generic_response(flow):
    c, accounts = flow
    _sign_up(c)
    first = c.post("/onboarding/start", json={"email": "someone.else@example.org"})
    again = c.post("/onboarding/start", json={"email": EMAIL.upper()})
    assert first.status_code == again.status_code == 202
    assert set(first.json()) == set(again.json()) and first.json()["message"] == again.json()["message"]
    # the decoy link carries a token that was never stored
    decoy = again.json()["verification_link"].split("token=", 1)[1]
    assert c.get("/onboarding/verify", params={"token": decoy}).status_code == 400
    assert accounts.by_email == {NORMAL: LINKED}


def test_second_sign_up_gets_the_next_patient(flow):
    c, accounts = flow
    _sign_up(c)
    assert _sign_up(c, email="second@example.org").json()["mrn"] == "PC-0000002"
    assert sorted(accounts.by_email.values()) == [LINKED, "00000000-0000-4000-8000-000000000002"]


def test_demo_logins_still_work_alongside(flow):
    c, _ = flow
    r = c.post("/auth/login", json={"username": "patient1", "password": "patient1"})
    assert r.status_code == 200 and r.json()["role"] == "patient"
