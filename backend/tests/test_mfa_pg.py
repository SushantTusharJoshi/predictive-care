"""SqlMfaStore on a real Postgres (PC_TEST_DATABASE_URL, see tests/conftest.py): the tables init_db creates, the
single-use rules, concurrent code attempts, the persisted 24-hour lockout, and that only ciphertext and digests
reach the tables."""
import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text

from app.data.models_mfa import SqlMfaStore
from app.services import mfa

pytestmark = pytest.mark.postgres
USER = "nurse.real@clinic.example"


@pytest.fixture()
def key(monkeypatch):
    monkeypatch.setattr(mfa.get_settings(), "mfa_encryption_key", Fernet.generate_key().decode())


def test_enrolment_and_single_use_rules(pg_db, key):
    store, run = SqlMfaStore(), pg_db.run
    secret = mfa.new_secret()

    assert run(store.get(USER)) is None and run(store.session_version(USER)) == 0
    assert run(store.start(USER, mfa.encrypt_secret(secret), "first")) is True
    assert run(store.start(USER, mfa.encrypt_secret(secret), "second")) is True      # a pending start is replaced
    codes = mfa.new_recovery_codes()
    assert run(store.confirm(USER, "first", 100, [])) is None                          # only the latest start
    assert run(store.confirm(USER, "second", 100, [mfa.hash_recovery_code(c) for c in codes])) == 1
    assert run(store.confirm(USER, "second", 101, [])) is None                         # once
    assert run(store.start(USER, mfa.encrypt_secret(mfa.new_secret()), "third")) is False   # enrolled: kept
    assert run(store.recovery_codes_left(USER)) == 10 and run(store.session_version(USER)) == 1

    assert run(store.use_step(USER, 100)) is False and run(store.use_step(USER, 101)) is True
    assert run(store.use_step(USER, 101)) is False
    digest = mfa.hash_recovery_code(codes[0])
    assert run(store.has_recovery_code(USER, digest)) is True
    assert run(store.use_recovery_code(USER, digest)) is True
    assert run(store.use_recovery_code(USER, digest)) is False
    assert run(store.has_recovery_code(USER, digest)) is False
    assert run(store.use_challenge("jti-1", USER)) is True and run(store.use_challenge("jti-1", USER)) is False

    with pg_db.sync.connect() as conn:
        stored = conn.execute(text("SELECT secret_enc FROM staff_mfa")).scalar_one()
        digests = conn.execute(text("SELECT code_sha256 FROM staff_mfa_recovery_codes")).scalars().all()
    assert secret not in stored and mfa.decrypt_secret(stored) == secret
    assert not any(mfa.normalize_code(c) in " ".join(digests) for c in codes)

    # disable and an admin reset move the session version on and clear the secret
    assert run(store.disable(USER)) == 2 and run(store.get(USER))["secret_enc"] is None
    assert run(store.admin_reset(USER, "admin.real")) == 3 and run(store.get(USER))["reset_at"] is not None
    assert run(store.admin_reset("nobody@clinic.example", "admin.real")) is None


def test_concurrent_attempts_are_counted_one_by_one(pg_db):
    store = SqlMfaStore()

    async def burst():
        return await asyncio.gather(*[store.reserve_attempt(USER) for _ in range(10)])

    outcomes = pg_db.run(burst())
    assert outcomes.count("ok") == 5 and outcomes.count("rate_limited") == 5


def test_lockout_persists_and_ends_or_resets(pg_db):
    t0 = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    run = pg_db.run
    locked_at = None
    for i in range(20):
        store = SqlMfaStore()      # a new store each time: the counts live in the database, not the process
        now = t0 + timedelta(minutes=6 * (i // 5))
        assert run(store.reserve_attempt(USER, now)) == "ok"
        if run(store.record_failure(USER, now)):
            locked_at = i
    assert locked_at == 19
    later = t0 + timedelta(hours=2)
    assert run(SqlMfaStore().reserve_attempt(USER, later)) == "locked"
    assert run(SqlMfaStore().reserve_attempt(USER, t0 + timedelta(minutes=18, hours=24, seconds=1))) == "ok"
    # an admin reset clears a lock straight away
    for i in range(20):
        run(SqlMfaStore().reserve_attempt(USER, later + timedelta(minutes=6 * (i // 5), hours=30)))
        run(SqlMfaStore().record_failure(USER, later + timedelta(minutes=6 * (i // 5), hours=30)))
    assert run(SqlMfaStore().reserve_attempt(USER, later + timedelta(hours=31))) == "locked"
    with pg_db.sync.begin() as conn:
        conn.execute(text("INSERT INTO staff_mfa (username, created_at, session_version) VALUES (:u, now(), 0)"),
                     {"u": USER})
    run(SqlMfaStore().admin_reset(USER, "admin.real"))
    assert run(SqlMfaStore().reserve_attempt(USER, later + timedelta(hours=31))) == "ok"
