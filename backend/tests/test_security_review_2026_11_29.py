"""Regression tests for the findings in docs/security/review-2026-11-29.md (one block per finding).

SR-1  /auth/login timing told whether an account exists (no bcrypt check when no account matched)
SR-2  the per-address limits inside onboarding, password reset and invite accept keyed on the proxy's address
SR-3  email sign-up (start, verify, complete) wrote no audit row, though it creates a patient record
SR-4  raw request paths (patient ids, MRNs, medication names, search text, sign-up tokens) went to the app logs
L-1   a JWT outlived a password reset and the demo-logins switch
L-2   the public demo admin could create real staff accounts and send invite email
L-3   EMAIL_PROVIDER defaulted to console in production, which returns the verification link to the caller
L-4   the production guards depended on ENVIRONMENT=production being set; production took a short JWT_SECRET
L-5   a 422 on the credential routes echoed the submitted password or token
L-6   /onboarding/verify took the token in the query string only
L-7   login throttling was per address only
L-8   (frontend) CSP and frame-ancestors: frontend/__tests__/security-headers.test.ts
L-9   the audit view hid what a staff invite granted; an invite copied another staff member's care team unchecked
L-10  one login name could become both a staff and a patient account under a race
"""
import json
import logging
import threading
import uuid
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

import app.data.database_pg as _db_mod
from app.services import auth, rate_limit
from app.services.onboarding import SlidingWindowLimiter
from tests.conftest import auth_header
from tests.conftest import login as demo_login
from tests.onboarding_fakes import Clock, make_service, token_from
from tests.test_staff_invites import (  # noqa: F401  (world: the invite fixture, by name)
    ADMIN,
    EMAIL,
    MRNS,
    NORMAL,
    P1,
    P2,
    REAL_PHYSICIAN,
    real_physician,
    world,
)
from tests.test_staff_invites import PASSWORD as INVITE_PASSWORD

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
        assert client.post("/onboarding/verify", json={"token": token}).status_code == 200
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
    token = demo_login(client, "physician").json()["token"]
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


# --- L-1: a password reset, or turning demo logins off, ends the tokens issued before it ---

@pytest.mark.postgres
def test_password_reset_and_demo_switch_end_older_tokens(pg_db, monkeypatch):
    from app.data.models_staff import SqlStaffCredentials, SqlStaffDirectory
    from app.main import app

    staff, new_password = "night.nurse@clinic.example", "a-brand-new-password"
    pg_db.run(SqlStaffDirectory().create_account(staff, "nurse", auth.pwd_ctx.hash(PASSWORD), "it.admin", []))
    with patch("app.main.init_db"), patch("app.main.close_db"), patch("app.main.load_models"), \
            TestClient(app) as c:
        app.state.limiter.reset()

        def login(username, password):
            r = c.post("/auth/login", json={"username": username, "password": password})
            assert r.status_code == 200, r.text
            return r.json()["token"]

        def me(token):
            return c.get("/auth/me", headers=auth_header(token)).status_code

        before, demo = login(staff, PASSWORD), demo_login(c, "physician").json()["token"]
        assert me(before) == me(demo) == 200
        assert pg_db.run(SqlStaffCredentials().update_password_hash(staff, auth.pwd_ctx.hash(new_password)))
        assert me(before) == 401
        assert me(login(staff, new_password)) == 200
        monkeypatch.delitem(auth.USERS, "physician")  # what DEMO_LOGINS=false does at the next start
        assert me(demo) == 401


# --- L-2: only a real admin sends or revokes invites; the demo admin may look ---

def test_demo_admin_may_list_invites_but_not_send_or_revoke(request):
    w = request.getfixturevalue("world")
    c = w["c"]
    demo = auth_header(demo_login(c, "admin").json()["token"])
    sent = c.post("/staff/invites", headers=demo, json={"email": EMAIL, "role": "nurse", "same_team_as": "physician"})
    assert sent.status_code == 403 and sent.json() == {"detail": "Your role is not authorized for this action"}
    assert w["store"].rows == {} and w["sender"].sent == []

    real = auth_header(c.post("/auth/login", json={"username": ADMIN, "password": ADMIN}).json()["token"])
    created = c.post("/staff/invites", headers=real, json={"email": EMAIL, "role": "nurse"})
    assert created.status_code == 202 and len(w["sender"].sent) == 1
    assert c.get("/staff/invites", headers=demo).status_code == 200
    revoke = f"/staff/invites/{created.json()['invite_id']}/revoke"
    assert c.post(revoke, headers=demo).status_code == 403
    assert c.post(revoke, headers=real).status_code == 200


# --- L-3: production never falls back to the console sender ---

def test_production_refuses_an_unset_email_provider():
    from app.services.email_sender import ConsoleEmailSender, EmailConfigError, sender_from_env

    for env in ({}, {"EMAIL_PROVIDER": " "}):
        with pytest.raises(EmailConfigError, match="EMAIL_PROVIDER is not set in production"):
            sender_from_env(env, environment="production")
    assert isinstance(sender_from_env({"EMAIL_PROVIDER": "console"}, environment="production"), ConsoleEmailSender)
    assert isinstance(sender_from_env({}, environment="development"), ConsoleEmailSender)


# --- L-4: Railway production counts as production; an undeclared ENVIRONMENT is logged loudly; production
# refuses a JWT_SECRET under 32 characters ---

def test_railway_production_counts_as_production_without_environment(monkeypatch, caplog):
    from app.config import Settings

    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_NAME", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u@db.internal:5432/pc")
    cfg = Settings(_env_file=None)
    assert cfg.environment == "production" and not cfg.environment_declared
    assert auth.demo_logins_enabled(cfg) is False
    with patch("app.services.auth.JWT_SECRET", "s" * 64), caplog.at_level(logging.ERROR, logger="app.services.auth"):
        auth.check_default_credentials(cfg, users={})
    assert any("ENVIRONMENT is not set" in r.getMessage() for r in caplog.records)

    monkeypatch.setenv("ENVIRONMENT", "staging")  # a declared value always wins
    assert Settings(_env_file=None).environment == "staging"


def test_production_refuses_a_jwt_secret_shorter_than_32_characters():
    prod, dev = SimpleNamespace(environment="production"), SimpleNamespace(environment="development")
    with patch("app.services.auth.JWT_SECRET", "s" * 31), pytest.raises(RuntimeError, match="shorter than 32"):
        auth.check_default_credentials(prod, users={})
    with patch("app.services.auth.JWT_SECRET", "s" * 31):
        auth.check_default_credentials(dev, users={})  # development and tests keep short secrets
    with patch("app.services.auth.JWT_SECRET", "s" * 32):
        auth.check_default_credentials(prod, users={})


# --- L-5: a 422 on a credential route names the field and the rule, never the value ---

def test_validation_errors_on_credential_routes_do_not_echo_the_input(client, monkeypatch):
    from app.routers import onboarding as routes

    service, _ = make_service()
    routes.set_onboarding_service(service)
    monkeypatch.setattr(_db_mod, "log_audit", AsyncMock())
    token, short = "t" * 43, "short-pw-9"
    try:
        responses = [
            client.post("/onboarding/complete", json={"token": token, "password": short}),
            client.post("/onboarding/verify", json={"token": "secret-tok"}),
            client.post("/auth/password-reset/confirm", json={"token": token, "new_password": "p" * 300}),
        ]
    finally:
        routes.set_onboarding_service(None)
    for r in responses:
        assert r.status_code == 422, r.text
        assert short not in r.text and "secret-tok" not in r.text and "p" * 300 not in r.text
        assert all("loc" in e and "input" not in e and "ctx" not in e for e in r.json()["detail"])


# --- L-6: the sign-up token travels only in a POST body ---

def test_verify_takes_the_token_in_a_post_body(client, monkeypatch):
    from app.routers import onboarding as routes

    service, parts = make_service()
    routes.set_onboarding_service(service)
    monkeypatch.setattr(_db_mod, "log_audit", AsyncMock())
    try:
        assert client.post("/onboarding/start", json={"email": "post.verify@example.org"}).status_code == 202
        token = token_from(parts["sender"].sent[-1])
        verified = client.post("/onboarding/verify", json={"token": token})
        done = client.post("/onboarding/complete", json={"token": token, "password": PASSWORD})
    finally:
        routes.set_onboarding_service(None)
    assert verified.status_code == 200 and verified.json()["status"] == "verified"
    assert done.status_code == 200, done.text
    # the older GET form is gone, so the token never has to travel in a request URL
    assert client.get("/onboarding/verify", params={"token": token}).status_code == 405


# --- L-7: failed logins are also counted per username, whatever the address ---

def test_login_is_throttled_per_username_across_addresses(client, behind_one_proxy, bcrypt_calls, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(auth.login_failures, "clock", clock)

    def login(username, password, n):
        return client.post("/auth/login", json={"username": username, "password": password},
                           headers=_from(f"203.0.113.{n}")).status_code

    assert [login(KNOWN, "wrong-password-123", n) for n in range(5)] == [401] * 5
    assert login(KNOWN.upper(), PASSWORD, 9) == 429  # the right password too, from a new address
    assert login("someone.else@example.org", "wrong-password-123", 10) == 401
    # demo names are refused here (they sign in through /auth/demo-login), so they never count or lock
    assert [login("physician", "wrong", n) for n in range(20, 26)] == [403] * 6
    assert demo_login(client, "physician", headers=_from("203.0.113.30")).status_code == 200
    clock.now += auth.login_failures.window
    assert login(KNOWN, PASSWORD, 31) == 200


# --- L-9: the audit view shows what an invite granted ---

def test_invite_audit_rows_show_what_the_invite_granted(request):
    w = request.getfixturevalue("world")
    c = w["c"]
    real = auth_header(c.post("/auth/login", json={"username": ADMIN, "password": ADMIN}).json()["token"])
    r = c.post("/staff/invites", headers=real,
               json={"email": EMAIL, "role": "physician", "care_team_mrns": list(MRNS)[:2], "same_team_as": "nurse"})
    assert r.status_code == 202, r.text
    (call,) = [cl for cl in w["audit"].await_args_list if cl.args[2] == "invite_staff"]
    row = SimpleNamespace(username=ADMIN, role="admin", action="invite_staff", resource="staff/invites",
                          patient_id_accessed=None, timestamp="t", details=call.kwargs["details"])
    shown = _db_mod.audit_row(row, None, None)["details"]
    assert shown == {"status": "sent", "role": "physician", "care_team_count": 2, "same_team": True,
                     "invite_id": r.json()["invite_id"]}


def _login(c, username, password=None):
    r = demo_login(c, username, password)
    assert r.status_code == 200, r.text
    return auth_header(r.json()["token"])


def _copied_team_invite(w, role="nurse", **extra):
    """A real admin invites EMAIL onto the demo physician's team (P1, P2); the invitee accepts."""
    c = w["c"]
    r = c.post("/staff/invites", headers=_login(c, ADMIN),
               json={"email": EMAIL, "role": role, "same_team_as": "physician", **extra})
    assert r.status_code == 202, r.text
    token = r.json()["invite_link"].split("token=", 1)[1]
    accepted = c.post("/staff/invites/accept", json={"token": token, "password": INVITE_PASSWORD})
    assert accepted.status_code == 200, accepted.text
    return r.json()["invite_id"]


def _audit_rows(w, action):
    return [cl for cl in w["audit"].await_args_list if cl.args[2] == action]


def test_copied_care_team_waits_for_a_physician_on_that_team(request):
    w = request.getfixturevalue("world")
    c = w["c"]
    invite_id = _copied_team_invite(w)
    (accept,) = _audit_rows(w, "accept_staff_invite")
    assert accept.kwargs["details"]["care_team_count"] == 0 and accept.kwargs["details"]["pending_count"] == 2

    # before any confirmation the new account sees none of the copied patients
    nurse = _login(c, NORMAL, INVITE_PASSWORD)
    assert w["dir"].team[NORMAL] == set()
    assert c.get(f"/patients/{P1}", headers=nurse).status_code == 403
    assert c.get(f"/patients/{P2}", headers=nurse).status_code == 403

    # a real physician with P1 on its team sees the request for P1 only, with the new account's full email
    w["dir"].team[REAL_PHYSICIAN] = {P1}
    with real_physician():
        doctor = _login(c, REAL_PHYSICIAN)
        listed = c.get("/staff/care-team-requests", headers=doctor).json()
        assert listed["can_decide"] is True
        (req,) = listed["requests"]
        assert req["invite_id"] == invite_id and req["staff"] == NORMAL and req["role"] == "nurse"
        assert req["mrns"] == ["PC-0000101"] and req["same_team_as"] == "physician" and req["invited_by"] == ADMIN
        confirmed = c.post(f"/staff/care-team-requests/{invite_id}/confirm", headers=doctor)
        assert confirmed.status_code == 200 and confirmed.json()["patient_count"] == 1
        assert c.post(f"/staff/care-team-requests/{invite_id}/confirm", headers=doctor).status_code == 404
        assert c.get("/staff/care-team-requests", headers=doctor).json()["requests"] == []

    assert c.get(f"/patients/{P1}", headers=nurse).status_code == 200
    assert c.get(f"/patients/{P2}", headers=nurse).status_code == 403  # no decision on P2 yet
    (row,) = _audit_rows(w, "confirm_care_team")
    assert row.args[:2] == (REAL_PHYSICIAN, "physician")
    shown = _db_mod.audit_row(SimpleNamespace(username=REAL_PHYSICIAN, role="physician", action="confirm_care_team",
                                              resource="staff/care-team-requests", patient_id_accessed=None,
                                              timestamp="t", details=row.kwargs["details"]), None, None)["details"]
    assert shown == {"status": "confirmed", "invite_id": invite_id, "care_team_count": 1}
    listed = c.get("/staff/invites", headers=_login(c, ADMIN)).json()["invites"]
    assert listed[0]["team_confirmation"] == {"pending": 1, "confirmed": 1, "declined": 0}


def test_a_declined_copied_team_is_never_granted(request):
    w = request.getfixturevalue("world")
    c = w["c"]
    invite_id = _copied_team_invite(w)
    w["dir"].team[REAL_PHYSICIAN] = {P1, P2}
    with real_physician():
        declined = c.post(f"/staff/care-team-requests/{invite_id}/decline", headers=_login(c, REAL_PHYSICIAN))
        assert declined.status_code == 200 and declined.json() == {"status": "declined", "invite_id": invite_id,
                                                                    "patient_count": 2}
        again = c.post(f"/staff/care-team-requests/{invite_id}/confirm", headers=_login(c, REAL_PHYSICIAN))
        assert again.status_code == 404
    nurse = _login(c, NORMAL, INVITE_PASSWORD)
    assert c.get(f"/patients/{P1}", headers=nurse).status_code == 403
    assert w["dir"].team[NORMAL] == set()
    (row,) = _audit_rows(w, "decline_care_team")
    assert row.kwargs["details"] == {"ok": True, "status": "declined", "invite_id": invite_id, "care_team_count": 2}
    assert not _audit_rows(w, "confirm_care_team")


@pytest.mark.parametrize("who", [ADMIN, "admin", "nurse", "coordinator", "pharmacist", "patient1"])
def test_only_a_physician_may_decide_a_copied_team(request, who):
    w = request.getfixturevalue("world")
    c = w["c"]
    invite_id = _copied_team_invite(w)
    w["dir"].team[who] = {P1, P2}  # even on the patients' team, these roles cannot decide
    headers = _login(c, who)
    for verb in ("confirm", "decline"):
        assert c.post(f"/staff/care-team-requests/{invite_id}/{verb}", headers=headers).status_code == 403
    assert c.get("/staff/care-team-requests", headers=headers).status_code == 403
    assert all(r["decision"] is None for r in w["dir"].held.values())
    assert w["dir"].team[NORMAL] == set()


def test_a_demo_physician_may_look_but_not_decide(request):
    w = request.getfixturevalue("world")
    c = w["c"]
    invite_id = _copied_team_invite(w)
    demo = _login(c, "physician")  # the public demo physician, on P1 and P2's team
    listed = c.get("/staff/care-team-requests", headers=demo).json()
    assert listed["can_decide"] is False
    (req,) = listed["requests"]
    assert req["staff"] == "n***@clinic.example" and NORMAL not in json.dumps(listed)
    assert c.post(f"/staff/care-team-requests/{invite_id}/confirm", headers=demo).status_code == 403
    assert all(r["decision"] is None for r in w["dir"].held.values())


def test_the_new_account_cannot_confirm_its_own_copied_team(request):
    w = request.getfixturevalue("world")
    c = w["c"]
    # a physician invite with P1 granted by MRN and the demo physician's team copied: P2 is held for it
    invite_id = _copied_team_invite(w, role="physician", care_team_mrns=["PC-0000101"])
    w["dir"].team[NORMAL].add(P2)  # even if its team somehow held P2, it is never asked about itself
    own = _login(c, NORMAL, INVITE_PASSWORD)
    assert c.get("/staff/care-team-requests", headers=own).json()["requests"] == []
    assert c.post(f"/staff/care-team-requests/{invite_id}/confirm", headers=own).status_code == 404
    assert [r["decision"] for r in w["dir"].held.values()] == [None]


def test_demo_admin_is_told_it_cannot_send_before_it_tries(request):
    w = request.getfixturevalue("world")
    c = w["c"]
    assert c.get("/staff/invites", headers=_login(c, "admin")).json()["can_send"] is False
    assert c.get("/staff/invites", headers=_login(c, ADMIN)).json()["can_send"] is True


@pytest.mark.postgres
def test_copied_team_rows_are_held_and_decided_once_on_postgres(pg_db):
    from datetime import UTC, datetime

    from app.data.models_staff import SqlStaffDirectory
    from app.services.staff_invites import HeldTeam

    p1, p2, invite = uuid.uuid4(), uuid.uuid4(), str(uuid.uuid4())
    with pg_db.sync.begin() as conn:
        for pid, mrn in ((p1, "PC-9999801"), (p2, "PC-9999802")):
            conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, mrn) "
                              "VALUES (:p, 'F', 'L', :m)"), {"p": pid, "m": mrn})
        conn.execute(text("INSERT INTO care_team (patient_id, staff_username, role) VALUES "
                          "(:a, 'dr.one', 'physician'), (:b, 'dr.one', 'physician'), (:a, 'dr.two', 'physician')"),
                     {"a": p1, "b": p2})
    d = SqlStaffDirectory()
    new = "copied.nurse@clinic.example"
    pg_db.run(d.create_account(new, "nurse", "h", "it.admin", [],
                               held=HeldTeam(invite_id=invite, source="dr.one", patient_ids=[str(p1), str(p2)])))

    def team_of_new():
        with pg_db.sync.connect() as conn:
            return set(conn.execute(text("SELECT patient_id FROM care_team WHERE staff_username = :u"),
                                    {"u": new}).scalars())

    assert team_of_new() == set()
    (req,) = pg_db.run(d.requests_for_physician("dr.two"))
    assert req.invite_id == invite and req.staff_username == new and req.mrns == ["PC-9999801"]
    assert pg_db.run(d.requests_for_physician(new)) == []
    now = datetime.now(UTC)
    assert pg_db.run(d.decide_requests(invite, "dr.two", "confirmed", now)) == [str(p1)]
    assert pg_db.run(d.decide_requests(invite, "dr.two", "confirmed", now)) == []
    assert team_of_new() == {p1}
    assert pg_db.run(d.decide_requests(invite, "dr.one", "declined", now)) == [str(p2)]
    assert team_of_new() == {p1}
    assert pg_db.run(d.request_counts([invite])) == {invite: {"pending": 0, "confirmed": 1, "declined": 1}}


# --- L-10: one login name is a staff account or a patient account, never both, even under a race ---

@pytest.mark.postgres
def test_staff_and_patient_insert_of_one_name_cannot_both_win(pg_db):
    name, pid = "both.ways@example.org", uuid.uuid4()
    with pg_db.sync.begin() as conn:
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, mrn) "
                          "VALUES (:p, 'F', 'L', 'PC-9999901')"), {"p": pid})
    outcome = {}

    def patient_insert():
        try:
            with pg_db.sync.begin() as conn:
                conn.execute(text("INSERT INTO patient_accounts (username, patient_id, email) VALUES (:u, :p, :u)"),
                             {"u": name, "p": pid})
            outcome["patient"] = "inserted"
        except IntegrityError:
            outcome["patient"] = "unique_violation"

    with pg_db.sync.begin() as staff:  # the invite accept, still open when the sign-up arrives
        staff.execute(text("INSERT INTO staff_accounts (username, role, password_hash) VALUES (:u, 'nurse', 'h')"),
                      {"u": name})
        racer = threading.Thread(target=patient_insert)
        racer.start()
        racer.join(timeout=1)
        assert racer.is_alive()  # waits on the login-name lock instead of checking before the staff row commits
    racer.join(timeout=10)
    assert outcome == {"patient": "unique_violation"}
    with pg_db.sync.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM patient_accounts WHERE username = :u"), {"u": name}).scalar() == 0
