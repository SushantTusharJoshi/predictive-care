"""In-memory stand-in for app.data.models_mfa.SqlMfaStore with the same rules (a pending secret is replaced, confirm
only once, a TOTP step and a recovery code are used once). conftest installs an empty one for every mocked-database
test, so staff logins there see no enrolment; tests/test_mfa.py fills it. Postgres tests use the real tables."""
from app.services import mfa


class FakeMfaStore:
    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.codes: dict[str, dict[str, bool]] = {}

    async def get(self, username):
        row = self.rows.get(username)
        return dict(row) if row else None

    async def start(self, username, secret_enc):
        row = self.rows.get(username)
        if row and row["confirmed_at"] is not None:
            return False
        self.rows[username] = {"username": username, "secret_enc": secret_enc, "confirmed_at": None,
                               "last_step": None}
        return True

    async def confirm(self, username, step, code_hashes):
        row = self.rows.get(username)
        if not row or row["confirmed_at"] is not None:
            return False
        row["confirmed_at"], row["last_step"] = "2026-12-01T00:00:00Z", step
        self.codes[username] = {h: False for h in code_hashes}
        return True

    async def use_step(self, username, step):
        row = self.rows.get(username)
        if not row or row["confirmed_at"] is None or (row["last_step"] is not None and row["last_step"] >= step):
            return False
        row["last_step"] = step
        return True

    async def use_recovery_code(self, username, code_sha256):
        codes = self.codes.get(username, {})
        if code_sha256 not in codes or codes[code_sha256]:
            return False
        codes[code_sha256] = True
        return True

    async def recovery_codes_left(self, username):
        return sum(1 for used in self.codes.get(username, {}).values() if not used)

    def enrol(self, username, secret, last_step=None):
        """An account that finished enrolment earlier."""
        self.rows[username] = {"username": username, "secret_enc": mfa.encrypt_secret(secret),
                               "confirmed_at": "2026-12-01T00:00:00Z", "last_step": last_step}
