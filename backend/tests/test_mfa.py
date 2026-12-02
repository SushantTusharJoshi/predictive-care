"""Two-factor sign-in for real staff accounts (NFR-4.3.2): app/services/mfa.py and app/routers/mfa.py.

The database is mocked: an in-memory store (tests/mfa_fakes.py) stands in for app.data.models_mfa.SqlMfaStore with
the same rules. The real SQL, including concurrent attempts, is in tests/test_mfa_pg.py.
"""
import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pyotp
import pytest
from cryptography.fernet import Fernet

from app.routers import mfa as routes
from app.services import auth, mfa
from app.services.rate_limit import limiter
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


@pytest.fixture()
def real_admin(monkeypatch):
    monkeypatch.setitem(auth.USERS, "admin.real", {"password": _HASH, "role": "admin", "name": "Admin",
                                                   "demo": False})
    return "admin.real"


def _password_step(client, username=None, password=PASSWORD):
    return client.post("/auth/login", json={"username": username or "dr.real", "password": password})


def _actions(audit):
    return [a for _, a, _ in audit]


def _signed_in(client, username=None):
    return auth_header(_password_step(client, username).json()["token"])


def _verify(client, challenge, code):
    return client.post("/auth/mfa/verify", json={"mfa_token": challenge, "code": code})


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
        assert mfa.MFA_ROLES == auth.MFA_ROLES


# ── sign-in ───────────────────────────────────────────────────────────────────

class TestSignIn:
    def test_not_enrolled_signs_in_as_before(self, client, store, key, audit, staff):
        r = _password_step(client)
        assert r.status_code == 200 and "token" in r.json() and "mfa_required" not in r.json()

    def test_enrolled_gets_a_challenge_not_a_session(self, client, store, key, audit, staff):
        store.enrol(staff, mfa.new_secret())
        body = _password_step(client).json()
        assert body["mfa_required"] is True and "token" not in body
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
        r = _verify(client, challenge, pyotp.TOTP(secret).now())
        assert r.status_code == 200
        me = client.get("/auth/me", headers=auth_header(r.json()["token"]))
        assert me.status_code == 200 and me.json()["role"] == "physician"
        assert ("dr.real", "mfa_verify_ok", {"method": "totp"}) in audit and "login" in _actions(audit)

    def test_a_code_is_accepted_once(self, client, store, key, audit, staff):
        secret = mfa.new_secret()
        store.enrol(staff, secret)
        code = pyotp.TOTP(secret).now()
        assert _verify(client, _password_step(client).json()["mfa_token"], code).status_code == 200
        assert _verify(client, _password_step(client).json()["mfa_token"], code).status_code == 401

    def test_a_challenge_works_once(self, client, store, key, audit, staff):
        secret = mfa.new_secret()
        store.enrol(staff, secret)
        challenge = _password_step(client).json()["mfa_token"]
        assert _verify(client, challenge, pyotp.TOTP(secret).now()).status_code == 200
        store.rows[staff]["last_step"] = None   # even with a fresh, unused code
        again = _verify(client, challenge, pyotp.TOTP(secret).now())
        assert again.status_code == 401 and "token" not in again.json()
        assert ("dr.real", "mfa_verify_fail", {"outcome": "challenge_used"}) in audit

    def test_wrong_codes_are_limited_per_account(self, client, store, key, audit, staff):
        secret = mfa.new_secret()
        store.enrol(staff, secret)
        challenge = _password_step(client).json()["mfa_token"]
        for _ in range(mfa.FAILURE_LIMIT):
            assert _verify(client, challenge, "000000").status_code == 401
        r = _verify(client, challenge, pyotp.TOTP(secret).now())
        assert r.status_code == 429 and "token" not in r.json()
        fails = [d for _, a, d in audit if a == "mfa_verify_fail"]
        assert fails.count({"outcome": "wrong_code"}) == mfa.FAILURE_LIMIT and {"outcome": "rate_limited"} in fails

    def test_concurrent_wrong_codes_get_at_most_five_checks(self, client, store, key, audit, staff, monkeypatch):
        store.enrol(staff, mfa.new_secret())
        challenge = _password_step(client).json()["mfa_token"]
        checks = []
        real = mfa.matching_step

        def counting(*args, **kwargs):
            checks.append(1)
            return real(*args, **kwargs)

        monkeypatch.setattr(mfa, "matching_step", counting)
        from app.main import app

        async def burst():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
                return await asyncio.gather(*[c.post("/auth/mfa/verify", json={"mfa_token": challenge,
                                                                               "code": "000000"})
                                              for _ in range(10)])

        statuses = sorted(r.status_code for r in asyncio.run(burst()))
        assert len(checks) <= mfa.FAILURE_LIMIT
        assert statuses.count(401) == len(checks) and statuses.count(429) == 10 - len(checks)

    def test_twenty_failures_in_a_day_lock_the_account_until_reset(self, client, store, key, audit, staff,
                                                                     real_admin):
        secret = mfa.new_secret()
        store.enrol(staff, secret)
        t = [datetime(2026, 12, 1, 8, 0, tzinfo=UTC)]
        store.clock = lambda: t[0]
        challenge = _password_step(client).json()["mfa_token"]
        for i in range(mfa.DAY_FAILURE_LIMIT):
            if i and i % mfa.FAILURE_LIMIT == 0:
                t[0] += timedelta(minutes=6)       # a new 5-minute window, the same day
                limiter.reset()                    # the per-address request limit is a different, real-time limit
                challenge = _password_step(client).json()["mfa_token"]
            assert _verify(client, challenge, "000000").status_code == 401
        assert [a for a in _actions(audit) if a == "mfa_locked"] == ["mfa_locked"]
        t[0] += timedelta(hours=1)
        limiter.reset()
        locked = _verify(client, _password_step(client).json()["mfa_token"], pyotp.TOTP(secret).now())
        assert locked.status_code == 429 and "24 hours" in locked.json()["message"]
        # an admin reset clears the lockout (and turns two-factor off; the account enrols again)
        r = client.post("/auth/mfa/reset", json={"username": staff, "password": PASSWORD},
                        headers=_signed_in(client, real_admin))
        assert r.status_code == 200 and staff not in store.attempts

    def test_the_lock_ends_after_24_hours(self, client, store, key, audit, staff):
        secret = mfa.new_secret()
        store.enrol(staff, secret)
        t = [datetime(2026, 12, 1, 8, 0, tzinfo=UTC)]
        store.clock = lambda: t[0]
        store.attempts[staff] = {"window_start": t[0], "window_count": 0, "day_start": t[0] - timedelta(hours=1),
                                 "day_count": 20, "locked_until": t[0] + timedelta(hours=23)}
        challenge = _password_step(client).json()["mfa_token"]
        assert _verify(client, challenge, pyotp.TOTP(secret).now()).status_code == 429
        t[0] += timedelta(hours=24)
        challenge = _password_step(client).json()["mfa_token"]
        assert _verify(client, challenge, pyotp.TOTP(secret).now()).status_code == 200
        assert staff not in store.attempts

    def test_recovery_code_works_once_and_is_audited(self, client, store, key, audit, staff):
        store.enrol(staff, mfa.new_secret())
        code = "ABCD-EFGH-IJKL-MNOP"
        store.codes[staff] = {mfa.hash_recovery_code(code): False}
        assert _verify(client, _password_step(client).json()["mfa_token"], code.lower()).status_code == 200
        assert _verify(client, _password_step(client).json()["mfa_token"], code).status_code == 401
        assert ("dr.real", "mfa_recovery_used", {"method": "recovery_code"}) in audit

    def test_missing_key_refuses_a_totp_but_a_recovery_code_still_works(self, client, store, key, audit, staff,
                                                                         monkeypatch):
        secret = mfa.new_secret()
        store.enrol(staff, secret)
        store.codes[staff] = {mfa.hash_recovery_code("ABCD-EFGH-IJKL-MNOP"): False}
        monkeypatch.setattr(mfa.get_settings(), "mfa_encryption_key", "")
        r = _verify(client, _password_step(client).json()["mfa_token"], pyotp.TOTP(secret).now())
        assert r.status_code == 503 and "MFA_ENCRYPTION_KEY" in r.json()["detail"] and "token" not in r.json()
        ok = _verify(client, _password_step(client).json()["mfa_token"], "ABCD-EFGH-IJKL-MNOP")
        assert ok.status_code == 200

    def test_status_lookup_failure_fails_closed(self, client, store, key, audit, staff, monkeypatch):
        monkeypatch.setattr(store, "get", AsyncMock(side_effect=RuntimeError("db down")))
        r = _password_step(client)
        assert r.status_code == 503 and "token" not in r.json()

    def test_a_session_token_is_not_a_challenge(self, client, store, key, audit, staff):
        secret = mfa.new_secret()
        session_token = _password_step(client).json()["token"]
        store.enrol(staff, secret, version=0)
        assert _verify(client, session_token, pyotp.TOTP(secret).now()).status_code == 401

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
        store.enrol("physician", mfa.new_secret(), version=5)
        r = login(client, "physician")
        assert r.status_code == 200 and r.json()["token"] and "mfa_required" not in r.json()
        assert client.get("/auth/me", headers=auth_header(r.json()["token"])).status_code == 200

    def test_demo_account_cannot_enrol(self, client, store, key, audit):
        token = login(client, "nurse").json()["token"]
        r = client.post("/auth/mfa/enroll/start", json={"password": "nurse"}, headers=auth_header(token))
        assert r.status_code == 403 and store.rows == {}
        status = client.get("/auth/mfa/status", headers=auth_header(token)).json()
        assert status["applies"] is False


# ── enrolment, disable and admin reset ────────────────────────────────────────

def _start(client, headers, password=PASSWORD):
    return client.post("/auth/mfa/enroll/start", json={"password": password}, headers=headers)


def _confirm(client, headers, enrolment_id, code):
    return client.post("/auth/mfa/enroll/confirm", json={"enrolment_id": enrolment_id, "code": code}, headers=headers)


def _enrol(client, staff):
    headers = _signed_in(client)
    start = _start(client, headers).json()
    done = _confirm(client, headers, start["enrolment_id"], pyotp.TOTP(start["secret"]).now()).json()
    return start["secret"], done, headers


class TestEnrolment:
    def test_without_key_enrolment_is_refused_and_nothing_stored(self, client, store, audit, staff, monkeypatch):
        monkeypatch.setattr(mfa.get_settings(), "mfa_encryption_key", "")
        r = _start(client, _signed_in(client))
        assert r.status_code == 503 and "MFA_ENCRYPTION_KEY" in r.json()["detail"] and store.rows == {}

    def test_start_needs_the_current_password(self, client, store, key, audit, staff):
        r = _start(client, _signed_in(client), password="not my password")
        assert r.status_code == 400 and store.rows == {}

    def test_wrong_passwords_at_start_count_toward_the_login_failure_limit(self, client, store, key, audit, staff):
        headers = _signed_in(client)
        for _ in range(auth.login_failures.limit):
            assert _start(client, headers, password="not my password").status_code == 400
        # the same per-username limit as /auth/login: the right password is refused there too, until it ages out
        assert _password_step(client).status_code == 429
        limiter.reset()                                   # past the per-account request limit, not the failure count
        assert _start(client, headers).status_code == 429 and store.rows == {}

    def test_a_right_password_at_start_clears_the_count(self, client, store, key, audit, staff):
        headers = _signed_in(client)
        for _ in range(auth.login_failures.limit - 1):
            _start(client, headers, password="not my password")
        assert _start(client, headers).status_code == 200
        assert not auth.login_failures.blocked(staff)

    def test_full_enrolment_ends_older_sessions(self, client, store, key, audit, staff):
        headers = _signed_in(client)
        start = _start(client, headers)
        assert start.status_code == 200 and "no-store" in start.headers["cache-control"]
        secret, enrolment_id = start.json()["secret"], start.json()["enrolment_id"]
        assert start.json()["otpauth_uri"].startswith("otpauth://totp/")
        stored = store.rows[staff]["secret_enc"]
        assert secret not in stored and mfa.decrypt_secret(stored) == secret
        assert "mfa_required" not in _password_step(client).json()      # not on until a code confirms it

        assert _confirm(client, headers, enrolment_id, "000000").status_code == 400
        ok = _confirm(client, headers, enrolment_id, pyotp.TOTP(secret).now())
        assert ok.status_code == 200
        codes = ok.json()["recovery_codes"]
        assert len(codes) == 10 and set(store.codes[staff]) == {mfa.hash_recovery_code(c) for c in codes}
        assert not any(c in str(store.codes) for c in codes)
        assert "mfa_enrol" in _actions(audit) and "mfa_enrol_start" in _actions(audit)
        # the session that enrolled gets a new token; the older token no longer works
        assert client.get("/auth/me", headers=headers).status_code == 401
        assert client.get("/auth/me", headers=auth_header(ok.json()["token"])).status_code == 200
        assert _password_step(client).json()["mfa_required"] is True
        assert _start(client, auth_header(ok.json()["token"])).status_code == 409

    def test_confirm_takes_only_the_latest_start(self, client, store, key, audit, staff):
        headers = _signed_in(client)
        first = _start(client, headers).json()
        second = _start(client, headers).json()
        assert _confirm(client, headers, first["enrolment_id"], pyotp.TOTP(first["secret"]).now()).status_code == 400
        assert _confirm(client, headers, second["enrolment_id"],
                        pyotp.TOTP(second["secret"]).now()).status_code == 200

    def test_a_start_that_loses_a_race_is_a_409_not_a_500(self, client, store, key, audit, staff, monkeypatch):
        headers = _signed_in(client)
        monkeypatch.setattr(store, "start", AsyncMock(side_effect=RuntimeError("duplicate key")))
        assert _start(client, headers).status_code == 409

    def test_patient_cannot_enrol_and_does_not_see_the_key_setting(self, client, store, key, audit):
        token = login(client, "patient1").json()["token"]
        assert client.post("/auth/mfa/enroll/start", json={"password": "x"},
                           headers=auth_header(token)).status_code == 403
        status = client.get("/auth/mfa/status", headers=auth_header(token)).json()
        assert status["applies"] is False and "key_configured" not in status

    def test_staff_see_the_key_setting(self, client, store, key, audit, staff):
        assert client.get("/auth/mfa/status", headers=_signed_in(client)).json()["key_configured"] is True


class TestDisableAndReset:
    def test_disable_needs_password_and_a_valid_code(self, client, store, key, audit, staff):
        secret, done, _ = _enrol(client, staff)
        headers = auth_header(done["token"])
        bad_password = client.post("/auth/mfa/disable", json={"password": "nope", "code": pyotp.TOTP(secret).now()},
                                   headers=headers)
        bad_code = client.post("/auth/mfa/disable", json={"password": PASSWORD, "code": "000000"}, headers=headers)
        assert bad_password.status_code == 400 and bad_code.status_code == 400
        store.rows[staff]["last_step"] = None
        ok = client.post("/auth/mfa/disable", json={"password": PASSWORD, "code": pyotp.TOTP(secret).now()},
                         headers=headers)
        assert ok.status_code == 200 and "mfa_disable" in _actions(audit)
        assert client.get("/auth/me", headers=headers).status_code == 401          # older sessions end
        assert client.get("/auth/me", headers=auth_header(ok.json()["token"])).status_code == 200
        assert "mfa_required" not in _password_step(client).json()

    def test_real_admin_resets_and_the_target_enrols_at_next_login(self, client, store, key, audit, staff,
                                                                    real_admin):
        _, done, _ = _enrol(client, staff)
        target_session = auth_header(done["token"])
        r = client.post("/auth/mfa/reset", json={"username": staff, "password": PASSWORD},
                        headers=_signed_in(client, real_admin))
        assert r.status_code == 200 and r.json() == {"username": staff, "reset": True, "enrolment_required": True}
        assert ("admin.real", "mfa_admin_reset", {"status": "reset", "target": staff}) in audit
        assert client.get("/auth/me", headers=target_session).status_code == 401
        nxt = _password_step(client).json()
        assert "mfa_required" not in nxt and nxt["mfa_enrolment_required"] is True
        assert "PC-" not in r.text   # account management only: no patient data

    def test_demo_admin_and_other_roles_cannot_reset(self, client, store, key, audit, staff):
        physician = _signed_in(client)
        store.enrol(staff, mfa.new_secret(), version=0)
        demo_admin = auth_header(login(client, "admin").json()["token"])
        body = {"username": staff, "password": PASSWORD}
        assert client.post("/auth/mfa/reset", json=body, headers=demo_admin).status_code == 403
        assert client.post("/auth/mfa/reset", json=body, headers=physician).status_code == 403
        assert store.rows[staff]["confirmed_at"] is not None

    def test_reset_needs_the_admins_own_password(self, client, store, key, audit, staff, real_admin):
        store.enrol(staff, mfa.new_secret())
        admin = _signed_in(client, real_admin)
        r = client.post("/auth/mfa/reset", json={"username": staff, "password": "not the admin password"},
                        headers=admin)
        assert r.status_code == 400 and store.rows[staff]["confirmed_at"] is not None
        assert "mfa_admin_reset" not in _actions(audit)
        missing = client.post("/auth/mfa/reset", json={"username": staff}, headers=admin)
        assert missing.status_code == 422 and store.rows[staff]["confirmed_at"] is not None

    def test_the_audit_view_shows_whose_two_factor_was_reset(self):
        from types import SimpleNamespace

        from app.data.database_pg import audit_row
        row = SimpleNamespace(username="admin.real", role="admin", action="mfa_admin_reset", resource="auth/mfa",
                              patient_id_accessed=None, timestamp="2026-12-01 23:00:00", aggregate_key=None,
                              details={"status": "reset", "target": "nurse.real@clinic.example"})
        assert audit_row(row, None, None)["details"] == {"status": "reset", "target": "nurse.real@clinic.example"}

    def test_reset_of_an_account_without_two_factor_is_not_found(self, client, store, key, audit, real_admin):
        r = client.post("/auth/mfa/reset", json={"username": "nobody@clinic.example", "password": PASSWORD},
                        headers=_signed_in(client, real_admin))
        assert r.status_code == 404
