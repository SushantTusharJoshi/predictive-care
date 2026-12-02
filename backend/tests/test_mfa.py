"""Two-factor sign-in for real staff accounts (NFR-4.3.2): app/services/mfa.py and app/routers/mfa.py.

The database is mocked: an in-memory store stands in for app.data.models_mfa.SqlMfaStore with the same rules
(a pending secret is replaced, confirm only once, a TOTP step and a recovery code are used once).
"""
from unittest.mock import AsyncMock

import pyotp
import pytest
from cryptography.fernet import Fernet

from app.routers import mfa as routes
from app.services import auth, mfa
from tests.conftest import auth_header, login

KEY = Fernet.generate_key().decode()
PASSWORD = "a long staff password"
_HASH = auth.pwd_ctx.hash(PASSWORD)


@pytest.fixture()
def store(mfa_store):
    """The in-memory store conftest installs for every mocked-database test (tests/mfa_fakes.py)."""
    return mfa_store


@pytest.fixture()
def key(monkeypatch):
    monkeypatch.setattr(mfa.get_settings(), "mfa_encryption_key", KEY)
    return KEY


@pytest.fixture()
def audit(monkeypatch):
    """Every audit row the login and the MFA routes write: (username, action, details)."""
    rows = []

    async def record(username, role, action, resource="", patient_id=None, details=None, ip="", user_agent=""):
        rows.append((username, action, details or {}))

    monkeypatch.setattr("app.main.log_audit", record)
    monkeypatch.setattr(routes, "log_audit", record)
    return rows


@pytest.fixture()
def staff(monkeypatch):
    """A real AUTH_USERS physician (not a demo account)."""
    monkeypatch.setitem(auth.USERS, "dr.real", {"password": _HASH, "role": "physician", "name": "Dr. Real",
                                                "demo": False})
    return "dr.real"


def _password_step(client, username=None, password=PASSWORD):
    return client.post("/auth/login", json={"username": username or "dr.real", "password": password})


def _actions(audit):
    return [a for _, a, _ in audit]


# ── the service ───────────────────────────────────────────────────────────────

class TestService:
    def test_secret_is_encrypted_and_round_trips(self, key):
        secret = mfa.new_secret()
        stored = mfa.encrypt_secret(secret)
        assert secret not in stored
        assert mfa.decrypt_secret(stored) == secret

    @pytest.mark.parametrize("value", ["", "   ", "not-a-fernet-key"])
    def test_missing_or_invalid_key_refuses(self, monkeypatch, value):
        monkeypatch.setattr(mfa.get_settings(), "mfa_encryption_key", value)
        assert not mfa.key_configured()
        with pytest.raises(mfa.MfaKeyMissing, match="MFA_ENCRYPTION_KEY"):
            mfa.encrypt_secret("JBSWY3DPEHPK3PXP")

    def test_a_different_key_cannot_decrypt(self, monkeypatch, key):
        stored = mfa.encrypt_secret("JBSWY3DPEHPK3PXP")
        monkeypatch.setattr(mfa.get_settings(), "mfa_encryption_key", Fernet.generate_key().decode())
        with pytest.raises(mfa.MfaKeyMissing):
            mfa.decrypt_secret(stored)

    def test_code_matches_within_one_step_of_drift_only(self):
        secret, now = mfa.new_secret(), 1_800_000_000
        totp = pyotp.TOTP(secret)
        step = mfa.current_step(now)
        assert mfa.matching_step(secret, totp.at(now), None, now) == step
        assert mfa.matching_step(secret, totp.at(now - 30), None, now) == step - 1
        assert mfa.matching_step(secret, totp.at(now + 30), None, now) == step + 1
        assert mfa.matching_step(secret, totp.at(now - 90), None, now) is None

    def test_a_used_step_is_not_accepted_again(self):
        secret, now = mfa.new_secret(), 1_800_000_000
        code = pyotp.TOTP(secret).at(now)
        step = mfa.matching_step(secret, code, None, now)
        assert mfa.matching_step(secret, code, step, now) is None

    def test_recovery_codes_are_random_and_hash_normalised(self):
        codes = mfa.new_recovery_codes()
        assert len(codes) == 10 and len(set(codes)) == 10
        assert all(len(mfa.normalize_code(c)) == 16 for c in codes)
        assert mfa.hash_recovery_code(codes[0]) == mfa.hash_recovery_code(codes[0].lower().replace("-", " "))
        assert codes[0] not in mfa.hash_recovery_code(codes[0])

    def test_applies_to_real_staff_roles_only(self):
        not_demo = lambda _u: False  # noqa: E731
        for role in ("physician", "nurse", "coordinator", "pharmacist", "admin"):
            assert mfa.applies_to("someone", role, not_demo)
        assert not mfa.applies_to("someone", "patient", not_demo)
        assert not mfa.applies_to("physician", "physician", auth.is_demo_login)


# ── sign-in ───────────────────────────────────────────────────────────────────

class TestSignIn:
    def test_not_enrolled_signs_in_as_before(self, client, store, key, audit, staff):
        r = _password_step(client)
        assert r.status_code == 200 and "token" in r.json() and "mfa_required" not in r.json()

    def test_enrolled_gets_a_challenge_not_a_session(self, client, store, key, audit, staff):
        store.enrol(staff, mfa.new_secret())
        body = _password_step(client).json()
        assert body["mfa_required"] is True and "token" not in body
        # the challenge token opens no route
        assert client.get("/auth/me", headers=auth_header(body["mfa_token"])).status_code == 401
        assert "login" not in _actions(audit)

    def test_wrong_password_never_reaches_the_second_factor(self, client, store, key, audit, staff):
        store.enrol(staff, mfa.new_secret())
        r = _password_step(client, password="wrong password here")
        assert r.status_code == 401 and "mfa_token" not in r.text

    def test_right_code_gives_a_working_session_and_audits(self, client, store, key, audit, staff):
        secret = mfa.new_secret()
        store.enrol(staff, secret)
        challenge = _password_step(client).json()["mfa_token"]
        r = client.post("/auth/mfa/verify", json={"mfa_token": challenge, "code": pyotp.TOTP(secret).now()})
        assert r.status_code == 200
        token = r.json()["token"]
        me = client.get("/auth/me", headers=auth_header(token))
        assert me.status_code == 200 and me.json()["role"] == "physician"
        assert ("dr.real", "mfa_verify_ok", {"method": "totp"}) in audit
        assert "login" in _actions(audit)

    def test_a_code_is_accepted_once(self, client, store, key, audit, staff):
        secret = mfa.new_secret()
        store.enrol(staff, secret)
        code = pyotp.TOTP(secret).now()
        first = client.post("/auth/mfa/verify", json={"mfa_token": _password_step(client).json()["mfa_token"],
                                                      "code": code})
        again = client.post("/auth/mfa/verify", json={"mfa_token": _password_step(client).json()["mfa_token"],
                                                      "code": code})
        assert first.status_code == 200 and again.status_code == 401

    def test_wrong_codes_are_rate_limited_per_account(self, client, store, key, audit, staff):
        secret = mfa.new_secret()
        store.enrol(staff, secret)
        challenge = _password_step(client).json()["mfa_token"]
        for _ in range(mfa.FAILURE_LIMIT):
            r = client.post("/auth/mfa/verify", json={"mfa_token": challenge, "code": "000000"})
            assert r.status_code == 401
        r = client.post("/auth/mfa/verify", json={"mfa_token": challenge, "code": pyotp.TOTP(secret).now()})
        assert r.status_code == 429 and "token" not in r.json()
        fails = [d for _, a, d in audit if a == "mfa_verify_fail"]
        assert fails.count({"outcome": "wrong_code"}) == mfa.FAILURE_LIMIT and {"outcome": "rate_limited"} in fails

    def test_recovery_code_works_once_and_is_audited(self, client, store, key, audit, staff):
        secret = mfa.new_secret()
        store.enrol(staff, secret)
        code = "ABCD-EFGH-IJKL-MNOP"
        store.codes[staff] = {mfa.hash_recovery_code(code): False}
        first = client.post("/auth/mfa/verify", json={"mfa_token": _password_step(client).json()["mfa_token"],
                                                      "code": code.lower()})
        again = client.post("/auth/mfa/verify", json={"mfa_token": _password_step(client).json()["mfa_token"],
                                                      "code": code})
        assert first.status_code == 200 and again.status_code == 401
        assert ("dr.real", "mfa_recovery_used", {"method": "recovery_code"}) in audit

    def test_missing_key_refuses_an_enrolled_account(self, client, store, key, audit, staff, monkeypatch):
        secret = mfa.new_secret()
        store.enrol(staff, secret)
        challenge = _password_step(client).json()["mfa_token"]
        monkeypatch.setattr(mfa.get_settings(), "mfa_encryption_key", "")
        r = client.post("/auth/mfa/verify", json={"mfa_token": challenge, "code": pyotp.TOTP(secret).now()})
        assert r.status_code == 503 and "MFA_ENCRYPTION_KEY" in r.json()["detail"] and "token" not in r.json()

    def test_status_lookup_failure_fails_closed(self, client, store, key, audit, staff, monkeypatch):
        monkeypatch.setattr(store, "get", AsyncMock(side_effect=RuntimeError("db down")))
        r = _password_step(client)
        assert r.status_code == 503 and "token" not in r.json()

    def test_a_session_token_is_not_a_challenge(self, client, store, key, audit, staff):
        secret = mfa.new_secret()
        session_token = _password_step(client).json()["token"]
        store.enrol(staff, secret)
        r = client.post("/auth/mfa/verify", json={"mfa_token": session_token, "code": pyotp.TOTP(secret).now()})
        assert r.status_code == 401

    def test_invited_staff_account_is_challenged(self, client, store, key, audit, monkeypatch):
        email = "nurse.real@clinic.example"
        monkeypatch.setattr(auth, "_staff_lookup", lambda u: {"username": email, "role": "nurse",
                                                              "password_hash": _HASH, "token_version": 0}
                            if u == email else None)
        store.enrol(email, mfa.new_secret())
        body = _password_step(client, username=email).json()
        assert body["mfa_required"] is True and "token" not in body


# ── demo accounts stay on the email form, unchanged ───────────────────────────

class TestDemoAccounts:
    def test_demo_login_is_unchanged_even_with_a_stored_record(self, client, store, key, audit):
        store.enrol("physician", mfa.new_secret())
        r = login(client, "physician")
        assert r.status_code == 200 and r.json()["token"] and "mfa_required" not in r.json()

    def test_demo_account_cannot_enrol(self, client, store, key, audit):
        token = login(client, "nurse").json()["token"]
        r = client.post("/auth/mfa/enroll/start", headers=auth_header(token))
        assert r.status_code == 403 and store.rows == {}
        status = client.get("/auth/mfa/status", headers=auth_header(token)).json()
        assert status["applies"] is False


# ── enrolment ─────────────────────────────────────────────────────────────────

class TestEnrolment:
    def _token(self, client):
        return _password_step(client).json()["token"]

    def test_without_key_enrolment_is_refused_and_nothing_stored(self, client, store, audit, staff, monkeypatch):
        monkeypatch.setattr(mfa.get_settings(), "mfa_encryption_key", "")
        r = client.post("/auth/mfa/enroll/start", headers=auth_header(self._token(client)))
        assert r.status_code == 503 and "MFA_ENCRYPTION_KEY" in r.json()["detail"]
        assert store.rows == {}

    def test_full_enrolment(self, client, store, key, audit, staff):
        headers = auth_header(self._token(client))
        start = client.post("/auth/mfa/enroll/start", headers=headers)
        assert start.status_code == 200 and "no-store" in start.headers["cache-control"]
        secret = start.json()["secret"]
        assert start.json()["otpauth_uri"].startswith("otpauth://totp/")
        stored = store.rows[staff]["secret_enc"]
        assert secret not in stored and mfa.decrypt_secret(stored) == secret
        # not enrolled until a code confirms it
        assert "mfa_required" not in _password_step(client).json()

        wrong = client.post("/auth/mfa/enroll/confirm", json={"code": "000000"}, headers=headers)
        assert wrong.status_code == 400
        ok = client.post("/auth/mfa/enroll/confirm", json={"code": pyotp.TOTP(secret).now()}, headers=headers)
        assert ok.status_code == 200
        codes = ok.json()["recovery_codes"]
        assert len(codes) == 10
        # only digests are kept
        assert set(store.codes[staff]) == {mfa.hash_recovery_code(c) for c in codes}
        assert not any(c in str(store.codes) for c in codes)
        assert "mfa_enrol" in _actions(audit) and "mfa_enrol_start" in _actions(audit)
        assert _password_step(client).json()["mfa_required"] is True
        # a second enrolment cannot replace the secret of an enrolled account
        assert client.post("/auth/mfa/enroll/start", headers=headers).status_code == 409

    def test_patient_cannot_enrol(self, client, store, key, audit):
        token = login(client, "patient1").json()["token"]
        assert client.post("/auth/mfa/enroll/start", headers=auth_header(token)).status_code == 403
