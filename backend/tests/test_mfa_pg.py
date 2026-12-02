"""SqlMfaStore on a real Postgres (PC_TEST_DATABASE_URL, see tests/conftest.py): the tables init_db creates, the
single-use rules for a TOTP step and a recovery code, and that only ciphertext and digests reach the tables."""
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text

from app.data.models_mfa import SqlMfaStore
from app.services import mfa

pytestmark = pytest.mark.postgres


@pytest.fixture()
def key(monkeypatch):
    monkeypatch.setattr(mfa.get_settings(), "mfa_encryption_key", Fernet.generate_key().decode())


def test_enrolment_and_single_use_rules(pg_db, key):
    store, user = SqlMfaStore(), "nurse.real@clinic.example"
    secret = mfa.new_secret()
    run = pg_db.run

    assert run(store.get(user)) is None
    assert run(store.start(user, mfa.encrypt_secret(secret))) is True
    # a pending secret may be replaced
    assert run(store.start(user, mfa.encrypt_secret(secret))) is True
    assert run(store.get(user))["confirmed_at"] is None

    codes = mfa.new_recovery_codes()
    assert run(store.confirm(user, 100, [mfa.hash_recovery_code(c) for c in codes])) is True
    assert run(store.confirm(user, 101, [])) is False                      # confirmed once
    assert run(store.start(user, mfa.encrypt_secret(mfa.new_secret()))) is False   # enrolled: not replaced
    assert run(store.recovery_codes_left(user)) == 10

    assert run(store.use_step(user, 100)) is False                         # the confirm step was used
    assert run(store.use_step(user, 101)) is True
    assert run(store.use_step(user, 101)) is False                         # no replay

    digest = mfa.hash_recovery_code(codes[0])
    assert run(store.use_recovery_code(user, digest)) is True
    assert run(store.use_recovery_code(user, digest)) is False
    assert run(store.use_recovery_code("someone.else@clinic.example", mfa.hash_recovery_code(codes[1]))) is False
    assert run(store.recovery_codes_left(user)) == 9

    with pg_db.sync.connect() as conn:
        stored = conn.execute(text("SELECT secret_enc FROM staff_mfa")).scalar_one()
        digests = conn.execute(text("SELECT code_sha256 FROM staff_mfa_recovery_codes")).scalars().all()
    assert secret not in stored and mfa.decrypt_secret(stored) == secret
    assert not any(mfa.normalize_code(c) in " ".join(digests) for c in codes)
