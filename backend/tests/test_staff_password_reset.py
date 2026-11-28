"""Staff password reset: invited staff (staff_accounts) reset through the same routes as patient sign-up
accounts, and a reset only ever writes to the kind of account it was issued for."""
import asyncio
from contextlib import asynccontextmanager

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from app.services import password_reset as pr
from app.services.auth import pwd_ctx
from app.services.password_reset import PATIENT, STAFF, AccountCredentials, PasswordResetService
from tests.notifications_fakes import InMemoryCredentialStore, InMemoryResetStore
from tests.onboarding_fakes import Clock, RecordingSender

STAFF_EMAIL = "dana.nurse@example.org"
PATIENT_EMAIL = "pat.signup@example.org"
SHARED = "both.kinds@example.org"   # never created by the app; here to prove the stores stay apart
NEW_PASSWORD = "a brand new staff passphrase"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def setup(monkeypatch):
    from app.routers import password_reset as routes

    audits = []

    async def fake_audit(*args, **kwargs):
        audits.append((args, kwargs))

    monkeypatch.setattr("app.data.database_pg.log_audit", fake_audit)
    staff = InMemoryCredentialStore({STAFF_EMAIL: STAFF_EMAIL, SHARED: SHARED})
    patients = InMemoryCredentialStore({PATIENT_EMAIL: PATIENT_EMAIL, SHARED: SHARED})
    sender, clock, store = RecordingSender(), Clock(), InMemoryResetStore()
    service = PasswordResetService(store=store, credentials=AccountCredentials(staff=staff, patients=patients),
                                   sender=sender, clock=clock, reset_url="http://localhost:3000/reset-password/confirm")
    app = FastAPI()
    app.include_router(routes.router)
    routes.set_password_reset_service(service)
    yield {"client": TestClient(app), "staff": staff, "patients": patients, "sender": sender, "clock": clock,
           "store": store, "audits": audits}
    routes.set_credential_store(None)


def _request(s, email) -> str:
    r = s["client"].post("/auth/password-reset/request", json={"email": email})
    assert r.status_code == 202
    return s["sender"].sent[-1].link.split("token=", 1)[1]


def _confirm(s, token, password=NEW_PASSWORD):
    return s["client"].post("/auth/password-reset/confirm", json={"token": token, "new_password": password})


def test_staff_reset_end_to_end(setup):
    s = setup
    token = _request(s, STAFF_EMAIL.upper())
    (row,) = s["store"].rows.values()
    assert row.username == f"staff:{STAFF_EMAIL}"
    assert row.expires_at - row.created_at == pr.TOKEN_TTL   # 30 minutes
    assert token not in repr(row)

    assert _confirm(s, token, "too short").status_code == 422
    ok = _confirm(s, token)
    assert ok.status_code == 200 and ok.json()["status"] == "password_updated"
    assert pwd_ctx.verify(NEW_PASSWORD, s["staff"].hashes[STAFF_EMAIL])   # bcrypt
    assert s["staff"].hashes[STAFF_EMAIL].startswith("$2")

    again = _confirm(s, token)
    assert again.status_code == 400   # single use

    audit_details = [a[1]["details"] for a in s["audits"]]
    # request and successful confirm carry the kind; the refused second confirm names no account
    assert [d.get("account_kind") for d in audit_details] == [STAFF, STAFF, None]
    text = repr(s["audits"])
    assert token not in text and NEW_PASSWORD not in text and STAFF_EMAIL not in text


def test_staff_token_expires_after_30_minutes(setup):
    s = setup
    token = _request(s, STAFF_EMAIL)
    s["clock"].advance(minutes=30)
    assert _confirm(s, token).status_code == 400
    assert s["staff"].hashes[STAFF_EMAIL] == "old-hash"


def test_answers_are_the_same_for_staff_patient_and_unknown(setup):
    s = setup
    bodies = {s["client"].post("/auth/password-reset/request", json={"email": e}).text
              for e in (STAFF_EMAIL, PATIENT_EMAIL, "nobody@example.org", "physician", "")}
    assert len(bodies) == 1
    assert len(s["sender"].sent) == 2


def test_staff_reset_never_touches_a_patient_account(setup):
    s = setup
    for email in (STAFF_EMAIL, SHARED):
        assert _confirm(s, _request(s, email)).status_code == 200
    assert set(s["patients"].hashes.values()) == {"old-hash"}
    assert pwd_ctx.verify(NEW_PASSWORD, s["staff"].hashes[SHARED])   # staff first, as at login


def test_patient_reset_never_touches_a_staff_account(setup):
    s = setup
    token = _request(s, PATIENT_EMAIL)
    (row,) = s["store"].rows.values()
    assert row.username == f"patient:{PATIENT_EMAIL}"
    assert _confirm(s, token).status_code == 200
    assert pwd_ctx.verify(NEW_PASSWORD, s["patients"].hashes[PATIENT_EMAIL])
    assert set(s["staff"].hashes.values()) == {"old-hash"}


def test_a_qualified_id_only_reaches_its_own_store():
    staff = InMemoryCredentialStore({SHARED: SHARED})
    patients = InMemoryCredentialStore({SHARED: SHARED})
    creds = AccountCredentials(staff=staff, patients=patients)
    assert run(creds.update_password_hash(f"patient:{SHARED}", "p-hash"))
    assert staff.hashes[SHARED] == "old-hash" and patients.hashes[SHARED] == "p-hash"
    assert run(creds.update_password_hash(f"staff:{SHARED}", "s-hash"))
    assert staff.hashes[SHARED] == "s-hash" and patients.hashes[SHARED] == "p-hash"
    # a row from before staff reset existed holds a bare patient username: patients only
    assert run(creds.update_password_hash(SHARED, "legacy"))
    assert staff.hashes[SHARED] == "s-hash" and patients.hashes[SHARED] == "legacy"
    assert run(creds.find_reset_account("nobody@example.org")) is None
    assert pr.split_account_id(f"{PATIENT}:x@y.org") == (PATIENT, "x@y.org")


# --- the Postgres stores: which table each one touches, and demo logins excluded ---

class _Recorder:
    def __init__(self, scalar=None, rowcount=1):
        self.statements, self._scalar, self._rowcount = [], scalar, rowcount

    def factory(self):
        rec = self

        class Result:
            rowcount = rec._rowcount

            def scalar(self):
                return rec._scalar

            def first(self):
                return (rec._scalar,) if rec._scalar else None

        class Session:
            async def execute(self, stmt, *a, **k):
                rec.statements.append(stmt)
                return Result()

        @asynccontextmanager
        async def get_session():
            yield Session()
        return get_session

    def tables(self) -> set[str]:
        out = set()
        for stmt in self.statements:
            if getattr(stmt, "table", None) is not None:
                out.add(stmt.table.name)
            for f in getattr(stmt, "get_final_froms", lambda: [])():
                out.add(f.name)
        return out


def test_staff_store_reads_and_writes_staff_accounts_only(monkeypatch):
    from app.data.models_staff import SqlStaffCredentials

    rec = _Recorder(scalar=STAFF_EMAIL)
    monkeypatch.setattr("app.data.database_pg.get_session", rec.factory())
    store = SqlStaffCredentials()
    assert run(store.find_reset_account(STAFF_EMAIL.upper())) == STAFF_EMAIL
    assert run(store.update_password_hash(STAFF_EMAIL, "$2b$hash"))
    assert rec.tables() == {"staff_accounts"}


def test_patient_store_reads_and_writes_patient_accounts_only(monkeypatch):
    from app.data.patient_accounts import SqlPatientAccounts

    rec = _Recorder(scalar=PATIENT_EMAIL)
    monkeypatch.setattr("app.data.database_pg.get_session", rec.factory())
    store = SqlPatientAccounts()
    assert run(store.find_reset_account(PATIENT_EMAIL)) == PATIENT_EMAIL
    assert run(store.update_password_hash(PATIENT_EMAIL, "$2b$hash"))
    assert rec.tables() == {"patient_accounts"}


def test_demo_logins_are_never_resettable(monkeypatch):
    from app.data.models_staff import SqlStaffCredentials
    from app.data.patient_accounts import SqlPatientAccounts
    from app.services.auth import USERS

    rec = _Recorder(scalar="should-not-be-read")
    monkeypatch.setattr("app.data.database_pg.get_session", rec.factory())
    for name in list(USERS)[:3]:
        assert run(SqlStaffCredentials().find_reset_account(name)) is None
        assert run(SqlPatientAccounts().find_reset_account(name)) is None
        assert run(SqlStaffCredentials().update_password_hash(name, "$2b$hash")) is False
    assert rec.statements == []
