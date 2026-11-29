"""Regression tests for the medium findings in docs/security/review-2026-11-29.md (one block per finding).

SR-1  /auth/login timing told whether an account exists (no bcrypt check when no account matched)
SR-2  the per-address limits inside onboarding, password reset and invite accept keyed on the proxy's address
SR-3  email sign-up (start, verify, complete) wrote no audit row, though it creates a patient record
SR-4  raw request paths (patient ids, MRNs, medication names, search text, sign-up tokens) went to the app logs
"""
import json
import logging
import uuid
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

import app.data.database_pg as _db_mod
from app.services import auth, rate_limit
from app.services.onboarding import SlidingWindowLimiter
from tests.conftest import auth_header
from tests.onboarding_fakes import Clock, make_service, token_from

BACKEND = Path(__file__).resolve().parents[1]
KNOWN = "known.patient@example.org"
PASSWORD = "a-long-demo-password"


# --- SR-1: login spends the same bcrypt work whether or not the account exists ---

@pytest.fixture()
def bcrypt_calls(monkeypatch):
    calls = []
    real = auth.pwd_ctx.verify

    def counting(secret, hashed):
        calls.append(hashed)
        return real(secret, hashed)

    monkeypatch.setattr(auth.pwd_ctx, "verify", counting)
    known_hash = auth.pwd_ctx.hash(PASSWORD)
    monkeypatch.setattr(auth, "_staff_lookup", lambda u: None)
    monkeypatch.setattr(auth, "_account_lookup",
                        lambda u: {"username": KNOWN, "password_hash": known_hash, "name": "Patient"}
                        if u.strip().lower() == KNOWN else None)
    return calls


@pytest.mark.parametrize("username", ["nobody@example.org", "no-such-configured-user"])
def test_unknown_account_costs_one_bcrypt_check_like_a_wrong_password(bcrypt_calls, username):
    assert auth.authenticate(KNOWN, "wrong-password-123") is None
    known_cost = len(bcrypt_calls)
    bcrypt_calls.clear()
    assert auth.authenticate(username, "wrong-password-123") is None
    assert len(bcrypt_calls) == known_cost == 1


def test_known_account_still_logs_in(bcrypt_calls):
    user = auth.authenticate(KNOWN, PASSWORD)
    assert user["username"] == KNOWN and user["role"] == "patient"


@pytest.mark.parametrize("body", [{"username": None, "password": "x"}, {"username": "a@b.org", "password": 5}])
def test_non_string_credentials_are_a_plain_401(client, body):
    assert client.post("/auth/login", json=body).status_code == 401


# --- SR-2: the service limiters see the client address the trusted proxy wrote ---

@pytest.fixture()
def behind_one_proxy(monkeypatch):
    monkeypatch.setattr(rate_limit.settings, "rate_limit_trusted_proxies", 1)


def _from(address):
    return {"X-Forwarded-For": address}


def test_sign_up_limit_is_per_client_not_per_proxy(client, behind_one_proxy, monkeypatch):
    from app.routers import onboarding as routes

    clock = Clock()
    service, _ = make_service(clock=clock, ip_limiter=SlidingWindowLimiter(1, timedelta(hours=1), clock))
    routes.set_onboarding_service(service)
    monkeypatch.setattr(_db_mod, "log_audit", AsyncMock())
    try:
        first = client.post("/onboarding/start", json={"email": "a@example.org"}, headers=_from("203.0.113.7"))
        other = client.post("/onboarding/start", json={"email": "b@example.org"}, headers=_from("198.51.100.4"))
        again = client.post("/onboarding/start", json={"email": "c@example.org"}, headers=_from("203.0.113.7"))
    finally:
        routes.set_onboarding_service(None)
    assert (first.status_code, other.status_code, again.status_code) == (202, 202, 429)


def test_password_reset_gets_the_client_address(client, behind_one_proxy, monkeypatch):
    from app.routers import password_reset as routes

    seen = []

    class Service:
        async def request_reset(self, email, ip=""):
            seen.append(ip)
            from app.services.password_reset import ResetResult
            return ResetResult(True, "no_account", "password_reset.request", "now")

    audit = AsyncMock()
    monkeypatch.setattr(_db_mod, "log_audit", audit)
    routes.set_password_reset_service(Service())
    try:
        r = client.post("/auth/password-reset/request", json={"email": "a@example.org"}, headers=_from("203.0.113.7"))
    finally:
        routes.set_credential_store(None)
    assert r.status_code == 202
    assert seen == ["203.0.113.7"]
    assert audit.await_args.kwargs["ip"] == "203.0.113.7"


def test_invite_accept_limit_gets_the_client_address(client, behind_one_proxy):
    from app.routers import staff_invites as routes

    seen = []

    class Service:
        def accept_allowed(self, ip):
            seen.append(ip)
            return False

    routes.set_staff_invite_service(Service())
    try:
        r = client.post("/staff/invites/accept", json={"token": "t" * 43, "password": PASSWORD},
                        headers=_from("203.0.113.7"))
    finally:
        routes.set_staff_invite_service(None)
    assert r.status_code == 429 and seen == ["203.0.113.7"]


# --- SR-3: every sign-up step writes an audit row, without the address or the token ---

def test_sign_up_steps_are_audited(client, monkeypatch):
    from app.routers import onboarding as routes

    service, parts = make_service()
    routes.set_onboarding_service(service)
    audit = AsyncMock()
    monkeypatch.setattr(_db_mod, "log_audit", audit)
    email = "New.Patient@Example.org"
    try:
        assert client.post("/onboarding/start", json={"email": email}).status_code == 202
        token = token_from(parts["sender"].sent[-1])
        assert client.get("/onboarding/verify", params={"token": token}).status_code == 200
        done = client.post("/onboarding/complete", json={"token": token, "password": PASSWORD})
    finally:
        routes.set_onboarding_service(None)
    assert done.status_code == 200, done.text
    rows = [(c.args, c.kwargs) for c in audit.await_args_list]
    assert [a[2] for a, _ in rows] == ["onboarding_start", "onboarding_verify", "onboarding_complete"]
    (pid,) = [p for p, r in parts["accounts"].patients.items() if r["source"] == "signup"]
    (user, role, _, _), kw = rows[-1]
    assert (user, role, kw["patient_id"]) == (email.lower(), "patient", pid)
    assert kw["details"]["mrn"] == done.json()["mrn"]
    for args, _ in rows[:2]:
        assert args[:2] == ("anonymous", "")
    dumped = json.dumps([[a[2:], kw] for a, kw in rows], default=str)
    assert token not in dumped and email.lower() not in dumped


# --- SR-4: logs carry the route template, never the raw path ---

def test_phi_log_line_has_the_route_template_not_the_raw_path(client, caplog, monkeypatch):
    monkeypatch.setattr("app.main.compute_trust_score", AsyncMock(return_value={"trust_score": 0.9}))
    monkeypatch.setattr("app.main.log_audit", AsyncMock())
    pid = str(uuid.uuid4())
    token = client.post("/auth/login", json={"username": "physician", "password": "physician"}).json()["token"]
    paths = [f"/patients/{pid}/trust-scores/Metformin", "/patients/PC-0000042/no-such-thing"]
    with caplog.at_level(logging.INFO, logger="app.middleware.hipaa"):
        statuses = [client.get(path, headers=auth_header(token)).status_code for path in paths]
    assert statuses == [200, 404]
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("PHI_ACCESS")]
    assert len(lines) == 2
    assert "path=/patients/{patient_id}/trust-scores/{medication_name} " in lines[0]
    assert "path=/patients (no matching route) " in lines[1]
    text = "\n".join(lines)
    assert pid not in text and "Metformin" not in text and "PC-0000042" not in text


@pytest.mark.parametrize("name", ["Dockerfile", "Procfile"])
def test_shipped_start_command_has_no_uvicorn_access_log(name):
    # uvicorn's access log writes the full path and query string of every request
    start = [line for line in (BACKEND / name).read_text().splitlines() if "uvicorn app.main:app" in line]
    assert start and all("--no-access-log" in line for line in start)
