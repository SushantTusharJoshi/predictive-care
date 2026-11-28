"""Email onboarding: tokens, rate limits, linking one existing synthetic patient, routes, logs."""
import asyncio
import hashlib
import logging
from pathlib import Path

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from app.services import onboarding as ob
from app.services.email_sender import ConsoleEmailSender
from app.services.onboarding import RateLimited, SignupProfile
from tests.onboarding_fakes import (
    SYNTHETIC_PATIENTS,
    make_service,
    token_from,
)

EMAIL = "Jordan.Test@Example.org"
NORMAL = "jordan.test@example.org"
PASSWORD = "correct-horse-battery"


def run(coro):
    return asyncio.run(coro)


def started(service, parts, email=EMAIL, ip="203.0.113.5"):
    result = run(service.start_signup(email, ip=ip))
    assert result.ok and result.status == "sent"
    return result, token_from(parts["sender"].sent[-1])


# --- tokens ---

def test_only_the_sha256_of_the_token_is_stored():
    service, parts = make_service()
    _, token = started(service, parts)
    (row,) = parts["store"].rows.values()
    assert row.token_sha256 == hashlib.sha256(token.encode()).hexdigest()
    assert row.email == NORMAL
    assert token not in repr(row.__dict__)
    assert row.expires_at - row.created_at == ob.TOKEN_TTL


def test_token_is_single_use():
    service, parts = make_service()
    _, token = started(service, parts)
    assert run(service.verify(token)).status == "verified"
    second = run(service.verify(token))
    assert not second.ok and second.status == "invalid_or_expired"


def test_token_expires_after_30_minutes():
    service, parts = make_service()
    _, token = started(service, parts)
    parts["clock"].advance(minutes=30)
    assert run(service.verify(token)).status == "invalid_or_expired"


def test_token_works_just_before_expiry():
    service, parts = make_service()
    _, token = started(service, parts)
    parts["clock"].advance(minutes=29, seconds=59)
    assert run(service.verify(token)).status == "verified"


def test_unknown_and_malformed_tokens_get_the_same_answer():
    service, _ = make_service()
    for bad in ("x" * 43, "short", "../../etc/passwd", None):
        assert run(service.verify(bad)).status == "invalid_or_expired"


# --- rate limits ---

def test_rate_limit_per_email():
    service, parts = make_service()
    for i in range(ob.EMAIL_LIMIT):
        started(service, parts, ip=f"203.0.113.{i}")
    with pytest.raises(RateLimited) as exc:
        run(service.start_signup(EMAIL.upper(), ip="198.51.100.1"))
    assert exc.value.scope == "email"
    parts["clock"].advance(minutes=15)
    started(service, parts, ip="198.51.100.1")


def test_rate_limit_per_ip():
    service, parts = make_service()
    for i in range(ob.IP_LIMIT):
        started(service, parts, email=f"user{i}@example.org", ip="203.0.113.9")
    with pytest.raises(RateLimited) as exc:
        run(service.start_signup("another@example.org", ip="203.0.113.9"))
    assert exc.value.scope == "ip"
    started(service, parts, email="another@example.org", ip="203.0.113.10")


@pytest.mark.parametrize("bad", ["", "no-at-sign", "a@b", "a@@b.org", "a..b@example.org",
                                 "x" * 65 + "@example.org", "a@" + "b" * 250 + ".org", "a b@example.org"])
def test_malformed_email_rejected(bad):
    service, _ = make_service()
    with pytest.raises(ValueError):
        run(service.start_signup(bad))


# --- creating the person's own patient row (nothing claimed, nothing prefilled) ---

def verified(service, parts, email=EMAIL):
    _, token = started(service, parts, email=email)
    assert run(service.verify(token)).ok
    return token


def _new_rows(parts):
    return {pid: row for pid, row in parts["accounts"].patients.items() if row["source"] == "signup"}


def test_complete_creates_exactly_one_new_patient_with_mrn_and_care_team():
    service, parts = make_service()
    before = {pid: dict(row) for pid, row in parts["accounts"].patients.items()}
    result = run(service.complete_signup(verified(service, parts), SignupProfile(first_name="Jordan")))
    assert result.ok and result.status == "created"
    new = _new_rows(parts)
    assert len(new) == 1
    (pid, row), = new.items()
    assert pid not in {p.patient_id for p in SYNTHETIC_PATIENTS}
    assert result.patient_id == pid and result.mrn == row["mrn"] == "PC-0000004"  # next after the highest MRN
    assert parts["accounts"].by_email == {NORMAL: pid}
    # every existing patient is untouched and nothing was copied from one
    assert {k: v for k, v in parts["accounts"].patients.items() if k != pid} == before
    assert row == {"mrn": "PC-0000004", "source": "signup", "first_name": "Jordan", "last_name": "",
                   "date_of_birth": None, "phone": None}
    roles = sorted(r for p, _, r in parts["accounts"].care_team if p == pid)
    assert roles == ["coordinator", "nurse", "pharmacist", "physician"]
    assert parts["accounts"].visits == []


def test_complete_stores_the_entered_visit():
    from datetime import date
    service, parts = make_service()
    run(service.complete_signup(verified(service, parts), SignupProfile(visit_type="telehealth",
                                                                        visit_date=date(2026, 12, 3))))
    (pid,) = _new_rows(parts)
    assert parts["accounts"].visits == [{"patient_id": pid, "visit_type": "telehealth",
                                         "visit_date": date(2026, 12, 3)}]


def test_second_account_gets_its_own_new_patient():
    service, parts = make_service()
    first = run(service.complete_signup(verified(service, parts, "one@example.org")))
    second = run(service.complete_signup(verified(service, parts, "two@example.org")))
    assert (first.mrn, second.mrn) == ("PC-0000004", "PC-0000005")
    assert len(_new_rows(parts)) == 2 and len(set(parts["accounts"].by_email.values())) == 2


def test_complete_needs_verify_first():
    service, parts = make_service()
    _, token = started(service, parts)
    assert run(service.complete_signup(token)).status == "invalid_or_expired"
    assert parts["accounts"].by_email == {} and not _new_rows(parts)


def test_complete_is_once_per_email():
    service, parts = make_service()
    token = verified(service, parts)
    assert run(service.complete_signup(token)).status == "created"
    again = run(service.complete_signup(token))
    assert not again.ok and again.status == "invalid_or_expired"
    assert len(parts["accounts"].by_email) == 1 and len(_new_rows(parts)) == 1


def test_complete_window_closes():
    service, parts = make_service()
    token = verified(service, parts)
    parts["clock"].advance(minutes=31)
    assert run(service.complete_signup(token)).status == "invalid_or_expired"


def test_signup_write_creates_no_clinical_rows():
    """The only Postgres writer of sign-up patients adds patients, care_team, signup_visits and
    patient_accounts rows; no clinical model is ever constructed there."""
    import inspect

    from app.data.patient_accounts import SqlPatientAccounts
    src = inspect.getsource(SqlPatientAccounts.create_signup_patient)
    for model in ("AdherenceEvent", "Encounter", "Medication", "Diagnosis", "LabResult", "Vital", "TrustScore",
                  "PharmacyRefill", "SchedulingRecommendation", "ReminderLog"):
        assert model not in src, model
    assert 'source="signup"' in src and "team_for" in src and "patient_mrn_seq" in src and "format_mrn" in src


def test_onboarding_service_never_claims_existing_patients():
    app_dir = Path(__file__).resolve().parents[1] / "app"
    for rel in ("services/onboarding.py", "routers/onboarding.py", "data/onboarding_store.py"):
        src = (app_dir / rel).read_text()
        assert "claimed_patient_ids" not in src and "unclaimed" not in src.replace("no unclaimed", "")
        assert "Patient(" not in src


# --- already linked emails: same public answer, nothing stored or sent ---

def test_start_for_linked_email_stores_and_sends_nothing():
    service, parts = make_service()
    run(service.complete_signup(verified(service, parts)))
    rows, sent = len(parts["store"].rows), len(parts["sender"].sent)
    result = run(service.start_signup(EMAIL))
    assert result.ok and result.status == "already_linked" and result.verification_id
    assert len(parts["store"].rows) == rows and len(parts["sender"].sent) == sent


# --- the email_verifications table ---

def test_email_verifications_table_shape():
    from app.data.models_onboarding import EmailVerification
    from app.data.models_pg import Base

    table = Base.metadata.tables["email_verifications"]
    assert table is EmailVerification.__table__
    assert {c.name for c in table.columns} == {"id", "email", "token_sha256", "created_at", "expires_at", "used_at"}
    assert table.c.token_sha256.type.length == 64 and table.c.token_sha256.unique


# --- logs and audit values ---

def test_no_email_or_token_in_logs_or_audit(caplog):
    caplog.set_level(logging.DEBUG)
    service, parts = make_service(sender=ConsoleEmailSender())
    start = run(service.start_signup(EMAIL, ip="203.0.113.5"))
    token = start.verification_link.split("token=", 1)[1]
    results = [start, run(service.verify(token)), run(service.complete_signup(token))]
    text = caplog.text.lower()
    assert caplog.records
    for secret in (NORMAL, "jordan", token.lower(), hashlib.sha256(token.encode()).hexdigest()):
        assert secret not in text
    for r in results:
        audit = repr(r.audit()).lower()
        assert NORMAL not in audit and token.lower() not in audit
    assert results[-1].audit()["event"] == "onboarding.complete" and results[-1].audit()["mrn"] == "PC-0000004"


# --- routes ---

@pytest.fixture()
def api():
    from app.routers import onboarding as routes

    service, parts = make_service(sender=ConsoleEmailSender())
    app = FastAPI()
    app.include_router(routes.router)
    routes.set_onboarding_service(service)
    with TestClient(app) as c:
        yield c, parts
    routes.set_onboarding_service(None)


def test_routes_full_flow(api):
    c, parts = api
    r = c.post("/onboarding/start", json={"email": EMAIL})
    assert r.status_code == 202 and r.json()["status"] == "accepted"
    token = r.json()["verification_link"].split("token=", 1)[1]
    r = c.get("/onboarding/verify", params={"token": token})
    assert r.status_code == 200 and r.json()["status"] == "verified"
    r = c.post("/onboarding/complete", json={"token": token, "password": PASSWORD, "first_name": "  Jordan  ",
                                             "last_name": "O'Neil-Smith"})
    assert r.status_code == 200
    body = r.json()
    assert body["mrn"] == "PC-0000004" and body["status"] == "created"
    (row,) = [r for r in parts["accounts"].patients.values() if r["source"] == "signup"]
    assert (row["first_name"], row["last_name"]) == ("Jordan", "O'Neil-Smith")
    assert "patient_id" not in body and "password" not in repr(body)
    stored = parts["accounts"].password_hash[NORMAL]
    assert stored.startswith("$2") and PASSWORD not in stored


@pytest.mark.parametrize("password", ["short", "elevenchars", " " * 12, "x" * 73, "\u00e9" * 37])
def test_complete_rejects_weak_or_overlong_passwords(api, password):
    c, parts = api
    r = c.post("/onboarding/complete", json={"token": "A" * 43, "password": password})
    assert r.status_code == 422 and not parts["accounts"].by_email


def test_start_answer_is_the_same_for_linked_and_new_emails(api):
    c, parts = api
    parts["accounts"].by_email["taken@example.org"] = SYNTHETIC_PATIENTS[0].patient_id
    taken = c.post("/onboarding/start", json={"email": "taken@example.org"})
    new = c.post("/onboarding/start", json={"email": "new@example.org"})
    assert taken.status_code == new.status_code == 202
    assert set(taken.json()) == set(new.json())
    assert taken.json()["message"] == new.json()["message"]
    decoy = taken.json()["verification_link"].split("token=", 1)[1]
    assert c.get("/onboarding/verify", params={"token": decoy}).status_code == 400


def test_bad_tokens_get_one_generic_answer(api):
    c, _ = api
    unknown = c.get("/onboarding/verify", params={"token": "A" * 43})
    assert unknown.status_code == 400 and unknown.json()["status"] == "invalid_or_expired"
    assert c.get("/onboarding/verify", params={"token": "bad token!"}).status_code == 422
    r = c.post("/onboarding/complete", json={"token": "A" * 43, "password": PASSWORD})
    assert r.status_code == 400 and r.json()["status"] == "invalid_or_expired"


@pytest.mark.parametrize("email", ["nope", "a@b", "x" * 300 + "@example.org"])
def test_start_validates_email(api, email):
    c, _ = api
    assert c.post("/onboarding/start", json={"email": email}).status_code == 422


def test_start_rate_limited_route(api):
    c, _ = api
    for _ in range(ob.EMAIL_LIMIT):
        assert c.post("/onboarding/start", json={"email": EMAIL}).status_code == 202
    r = c.post("/onboarding/start", json={"email": EMAIL})
    assert r.status_code == 429 and "verification_link" not in r.json()


def test_routes_return_503_until_wired():
    from app.routers import onboarding as routes

    routes.set_onboarding_service(None)
    app = FastAPI()
    app.include_router(routes.router)
    with TestClient(app) as c:
        assert c.post("/onboarding/start", json={"email": EMAIL}).status_code == 503


def test_router_is_wired_in_main():
    from app.main import app

    paths = {route.path for route in app.routes}
    assert {"/onboarding/start", "/onboarding/verify", "/onboarding/complete"} <= paths
