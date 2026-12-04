"""SqlPatientAccounts and the login lookup on a real Postgres (PC_TEST_DATABASE_URL, see tests/conftest.py).

Each test gets its own empty database (pg_fresh_url): the fixture builds the older patient_accounts shape there.
"""
import asyncio
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

import app.data.database_pg as db
from app.data import patient_accounts as pa
from app.data.models_caregivers import CaregiverAccount
from app.data.models_pg import Base, Patient, PatientAccount
from app.data.models_staff import StaffAccount
from app.services.auth import pwd_ctx
from app.services.onboarding import EmailAlreadyLinked, PatientAlreadyClaimed

pytestmark = pytest.mark.postgres
P1, P2 = str(uuid.UUID(int=1)), str(uuid.UUID(int=2))


@pytest.fixture()
def pg(monkeypatch, pg_fresh_url):
    url = pg_fresh_url.render_as_string(hide_password=False)
    sync = create_engine(url, poolclass=NullPool)
    with sync.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS patient_accounts"))
        conn.execute(text("DROP TABLE IF EXISTS patients CASCADE"))
        # staff_accounts too: is_email_linked checks invited staff logins (PR #54), and caregiver logins (FR-3.3.5)
        Base.metadata.create_all(conn, tables=[Patient.__table__, StaffAccount.__table__, CaregiverAccount.__table__])
        # the older patient_accounts shape: no password_hash, no unique patient_id
        conn.execute(text("CREATE TABLE patient_accounts (username VARCHAR(100) PRIMARY KEY, patient_id UUID NOT NULL "
                          "REFERENCES patients(patient_id), email VARCHAR(254) UNIQUE, email_verified_at TIMESTAMP, "
                          "created_at TIMESTAMP DEFAULT now(), CONSTRAINT ck_patient_accounts_email_lower "
                          "CHECK (email = lower(email)))"))
        for pid in (P1, P2):
            conn.execute(Patient.__table__.insert(), [{"patient_id": uuid.UUID(pid), "first_name": "F",
                                                       "last_name": "L", "mrn": f"PC-{pid[-7:]}"}])
        pa.ensure_schema(conn)
        pa.ensure_schema(conn)  # idempotent
    async_url = pg_fresh_url.set(drivername="postgresql+asyncpg")

    def session_factory():
        return async_sessionmaker(create_async_engine(async_url, poolclass=NullPool), class_=AsyncSession,
                                  expire_on_commit=False)

    monkeypatch.setattr(db, "get_async_session_factory", session_factory)
    monkeypatch.setattr(db, "get_sync_session_factory", lambda: sessionmaker(bind=sync))
    yield sync
    sync.dispose()


def test_schema_upgrade_adds_password_hash_and_unique_patient(pg):
    with pg.connect() as conn:
        cols = {r[0] for r in conn.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'patient_accounts'"))}
        idx = {r[0] for r in conn.execute(text("SELECT indexname FROM pg_indexes WHERE tablename = 'patient_accounts'"))}
    assert "password_hash" in cols and "uq_patient_accounts_patient_id" in idx


def test_link_lookup_and_unique_violations(pg):
    accounts = pa.SqlPatientAccounts()
    hashed = pwd_ctx.hash("a-long-demo-password")
    asyncio.run(accounts.link_patient_account("New@Example.org", P1, password_hash=hashed))
    assert asyncio.run(accounts.is_email_linked("new@example.org"))
    assert asyncio.run(accounts.claimed_patient_ids()) == {P1}
    with pytest.raises(EmailAlreadyLinked):
        asyncio.run(accounts.link_patient_account("new@example.org", P2))
    with pytest.raises(PatientAlreadyClaimed):
        asyncio.run(accounts.link_patient_account("other@example.org", P1))
    with pytest.raises(EmailAlreadyLinked):
        asyncio.run(accounts.link_patient_account("patient1", P2))  # a static login name
    with pg.connect() as conn:
        row = conn.execute(text("SELECT username, email, email_verified_at, password_hash FROM patient_accounts")).one()
    assert row.username == row.email == "new@example.org" and row.email_verified_at is not None
    login = pa.lookup_login(" NEW@example.org ")
    assert login["username"] == "new@example.org" and pwd_ctx.verify("a-long-demo-password", login["password_hash"])
    assert pa.lookup_login("other@example.org") is None and pa.lookup_login("patient1") is None
    assert PatientAccount.__table__.c.password_hash is not None
