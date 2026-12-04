"""Two-factor sign-in is required for real staff (NFR-4.3.2): auth.require_role and app/routers/mfa.py.

A real staff account (physician, nurse, coordinator, pharmacist or admin; AUTH_USERS or invited) that has not enrolled
gets `mfa_enrolment_required` at sign-in and 403 on every staff route until it enrols. GET /auth/me and the
/auth/mfa routes stay open so it can. Demo accounts and patients are unchanged.

Marked `mfa_gate`: conftest's stand-in (an account with no two-factor record counts as enrolled) is off here.
"""
import asyncio

import pyotp
import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException

from app.services import auth, mfa
from tests.conftest import auth_header, login

pytestmark = pytest.mark.mfa_gate

KEY = Fernet.generate_key().decode()
PASSWORD = "a long staff password"
_HASH = auth.pwd_ctx.hash(PASSWORD)
STAFF_ROLES = ("physician", "nurse", "coordinator", "pharmacist", "admin")
METRICS = "/models/metrics"          # physician and admin may read it; no database needed
SETUP = {"detail": auth.MFA_SETUP_REQUIRED}


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setattr(mfa.get_settings(), "mfa_encryption_key", KEY)


@pytest.fixture(autouse=True)
def quiet_audit(monkeypatch):
    async def record(*args, **kwargs):
        return None
    monkeypatch.setattr("app.main.log_audit", record)
    monkeypatch.setattr("app.routers.mfa.log_audit", record)


def _real(monkeypatch, role: str) -> str:
    name = f"real.{role}"
    monkeypatch.setitem(auth.USERS, name, {"password": _HASH, "role": role, "name": name, "demo": False})
    return name


def _sign_in(client, name: str) -> dict:
    r = client.post("/auth/login", json={"username": name, "password": PASSWORD})
    assert r.status_code == 200
    return r.json()


def _passes_staff_gate(token: str) -> bool:
    """Whether auth.require_role lets this session through (any role allowed, so only the two-factor rule decides)."""
    try:
        asyncio.run(auth.require_role(auth.ALL_ROLES)(authorization=f"Bearer {token}"))
        return True
    except HTTPException as exc:
        assert exc.detail == auth.MFA_SETUP_REQUIRED
        return False


def _enrol(client, token: str) -> str:
    headers = auth_header(token)
    start = client.post("/auth/mfa/enroll/start", json={"password": PASSWORD}, headers=headers).json()
    done = client.post("/auth/mfa/enroll/confirm", headers=headers,
                       json={"enrolment_id": start["enrolment_id"], "code": pyotp.TOTP(start["secret"]).now()})
    assert done.status_code == 200
    return done.json()["token"]


@pytest.mark.parametrize("role", STAFF_ROLES)
def test_real_staff_without_two_factor_is_sent_to_enrolment_and_refused_staff_routes(client, monkeypatch, role):
    body = _sign_in(client, _real(monkeypatch, role))
    assert body["mfa_enrolment_required"] is True and "mfa_required" not in body
    headers = auth_header(body["token"])
    for path in ("/patients", METRICS, "/approvals/queue", "/schedule/care-team"):
        r = client.get(path, headers=headers)
        assert r.status_code == 403 and r.json() == SETUP, path
    # what it needs to set two-factor up stays open
    assert client.get("/auth/me", headers=headers).status_code == 200
    status = client.get("/auth/mfa/status", headers=headers)
    assert status.status_code == 200 and status.json()["applies"] is True and status.json()["enrolled"] is False


def test_an_older_session_token_is_refused_too(client, monkeypatch):
    """A token issued before this rule (no sign-in since) is checked on every request, not only at sign-in."""
    name = _real(monkeypatch, "physician")
    token = auth.create_token({"username": name, "role": "physician", "name": name})
    r = client.get(METRICS, headers=auth_header(token))
    assert r.status_code == 403 and r.json() == SETUP and not _passes_staff_gate(token)


def test_invited_staff_account_must_enrol_too(client, monkeypatch):
    email = "nurse.new@clinic.example"
    monkeypatch.setattr(auth, "_staff_lookup", lambda u: {"username": email, "role": "nurse", "password_hash": _HASH,
                                                          "token_version": 0} if u == email else None)
    body = _sign_in(client, email)
    assert body["mfa_enrolment_required"] is True
    r = client.get("/patients", headers=auth_header(body["token"]))
    assert r.status_code == 403 and r.json() == SETUP


@pytest.mark.parametrize("role", ("physician", "admin"))
def test_after_enrolling_the_staff_routes_open(client, monkeypatch, role):
    name = _real(monkeypatch, role)
    token = _enrol(client, _sign_in(client, name)["token"])
    assert client.get(METRICS, headers=auth_header(token)).status_code == 200
    # and the next sign-in is the usual password-then-code challenge, no enrolment prompt
    nxt = client.post("/auth/login", json={"username": name, "password": PASSWORD}).json()
    assert nxt["mfa_required"] is True and "mfa_enrolment_required" not in nxt


def test_turning_two_factor_off_closes_the_staff_routes_again(client, monkeypatch, mfa_store):
    name = _real(monkeypatch, "physician")
    token = _enrol(client, _sign_in(client, name)["token"])
    mfa_store.rows[name]["last_step"] = None      # the enrolment code's step, so the same code may turn it off
    secret = mfa.decrypt_secret(mfa_store.rows[name]["secret_enc"])
    off = client.post("/auth/mfa/disable", json={"password": PASSWORD, "code": pyotp.TOTP(secret).now()},
                      headers=auth_header(token))
    assert off.status_code == 200
    r = client.get(METRICS, headers=auth_header(off.json()["token"]))
    assert r.status_code == 403 and r.json() == SETUP


def test_an_unenrolled_admin_cannot_reset_someone_elses_two_factor(client, monkeypatch, mfa_store):
    """Removing another account's second factor needs an admin who has two-factor on."""
    target = _real(monkeypatch, "nurse")
    _enrol(client, _sign_in(client, target)["token"])
    admin = _sign_in(client, _real(monkeypatch, "admin"))["token"]
    r = client.post("/auth/mfa/reset", json={"username": target, "password": PASSWORD}, headers=auth_header(admin))
    assert r.status_code == 403 and r.json() == SETUP
    assert mfa_store.rows[target]["confirmed_at"] is not None


def test_an_enrolled_admin_resets_and_the_account_is_refused_until_it_enrols_again(client, monkeypatch):
    target = _real(monkeypatch, "nurse")
    target_token = _enrol(client, _sign_in(client, target)["token"])
    admin = _enrol(client, _sign_in(client, _real(monkeypatch, "admin"))["token"])
    r = client.post("/auth/mfa/reset", json={"username": target, "password": PASSWORD}, headers=auth_header(admin))
    assert r.status_code == 200
    assert client.get("/patients", headers=auth_header(target_token)).status_code == 401   # its sessions ended
    again = _sign_in(client, target)
    assert again["mfa_enrolment_required"] is True
    assert client.get("/patients", headers=auth_header(again["token"])).json() == SETUP


def test_startup_logs_an_error_when_the_key_is_missing_and_real_staff_exist(monkeypatch, caplog):
    monkeypatch.setattr(mfa.get_settings(), "mfa_encryption_key", "")
    assert mfa.warn_if_key_missing({"dr.real": {"role": "physician", "demo": False}}, "test") is True
    assert "MFA_ENCRYPTION_KEY" in caplog.text
    assert mfa.warn_if_key_missing({}, "production") is True                       # invited staff may exist
    assert mfa.warn_if_key_missing({"physician": {"role": "physician", "demo": True}}, "test") is False
    monkeypatch.setattr(mfa.get_settings(), "mfa_encryption_key", KEY)
    assert mfa.warn_if_key_missing({"dr.real": {"role": "physician", "demo": False}}, "production") is False


@pytest.mark.parametrize("name", ("admin", "physician", "dr.patel", "nurse", "rn.williams", "coordinator",
                                  "pharmacist", "ph.chen"))
def test_demo_staff_accounts_are_unchanged(client, name):
    r = login(client, name)
    assert r.status_code == 200 and "mfa_enrolment_required" not in r.json() and "mfa_required" not in r.json()
    headers = auth_header(r.json()["token"])
    assert _passes_staff_gate(r.json()["token"])
    if auth.USERS[name]["role"] in ("physician", "admin"):
        assert client.get(METRICS, headers=headers).status_code == 200


def test_demo_account_stays_exempt_even_with_a_stored_record(client, mfa_store):
    mfa_store.rows["physician"] = {"username": "physician", "secret_enc": None, "pending_nonce": "x",
                                   "confirmed_at": None, "last_step": None, "session_version": 0, "reset_at": None}
    token = login(client, "physician").json()["token"]
    assert client.get(METRICS, headers=auth_header(token)).status_code == 200


def test_patients_are_unchanged(client, monkeypatch):
    demo = login(client, "patient1").json()
    assert "mfa_enrolment_required" not in demo and _passes_staff_gate(demo["token"])

    email = "pat.signup@example.test"
    monkeypatch.setattr(auth, "_account_lookup", lambda u: {"username": email, "password_hash": _HASH,
                                                            "name": "Pat", "token_version": 0} if u == email else None)
    own = _sign_in(client, email)
    assert own["role"] == "patient" and "mfa_enrolment_required" not in own and _passes_staff_gate(own["token"])
