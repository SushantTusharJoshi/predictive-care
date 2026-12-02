"""In-memory stand-in for app.data.models_mfa.SqlMfaStore with the same rules: a pending secret is replaced and
confirm takes only the latest start, a TOTP step, a recovery code and a challenge are used once, and attempts are
counted before a check (5 per 5-minute window, 20 failures in 24 hours lock for 24 hours). No method awaits inside
its read-and-write, so under asyncio each one is atomic, as the single UPDATE is on Postgres. conftest installs an
empty one for every mocked-database test, so staff logins there see no enrolment; tests/test_mfa.py fills it.
Postgres tests use the real tables (tests/test_mfa_pg.py)."""
from datetime import UTC, datetime, timedelta

from app.services import mfa

WINDOW, WINDOW_LIMIT = timedelta(minutes=5), 5
DAY, DAY_LIMIT = timedelta(hours=24), 20


class FakeMfaStore:
    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.codes: dict[str, dict[str, bool]] = {}
        self.attempts: dict[str, dict] = {}
        self.challenges: set[str] = set()
        self.clock = lambda: datetime.now(UTC)

    async def get(self, username):
        row = self.rows.get(username)
        return dict(row) if row else None

    async def session_version(self, username):
        return int(self.rows.get(username, {}).get("session_version", 0))

    async def start(self, username, secret_enc, nonce):
        row = self.rows.get(username)
        if row and row["confirmed_at"] is not None:
            return False
        version = row["session_version"] if row else 0
        reset_at = row.get("reset_at") if row else None
        self.rows[username] = {"username": username, "secret_enc": secret_enc, "pending_nonce": nonce,
                               "confirmed_at": None, "last_step": None, "session_version": version,
                               "reset_at": reset_at}
        return True

    async def confirm(self, username, nonce, step, code_hashes):
        row = self.rows.get(username)
        if not row or row["confirmed_at"] is not None or row["pending_nonce"] != nonce or not row["secret_enc"]:
            return None
        row.update(confirmed_at="2026-12-01T00:00:00Z", last_step=step, pending_nonce=None, reset_at=None,
                   session_version=row["session_version"] + 1)
        self.codes[username] = {h: False for h in code_hashes}
        return row["session_version"]

    def _turn_off(self, username, reset):
        row = self.rows.get(username)
        if not row:
            return None
        row.update(secret_enc=None, pending_nonce=None, confirmed_at=None, last_step=None,
                   session_version=row["session_version"] + 1)
        if reset:
            row["reset_at"] = "2026-12-01T00:00:00Z"
        self.codes.pop(username, None)
        self.attempts.pop(username, None)
        return row["session_version"]

    async def disable(self, username):
        return self._turn_off(username, False)

    async def admin_reset(self, username, admin):
        return self._turn_off(username, True)

    async def use_step(self, username, step):
        row = self.rows.get(username)
        if not row or row["confirmed_at"] is None or (row["last_step"] is not None and row["last_step"] >= step):
            return False
        row["last_step"] = step
        return True

    async def has_recovery_code(self, username, code_sha256):
        return self.codes.get(username, {}).get(code_sha256) is False

    async def use_recovery_code(self, username, code_sha256):
        codes = self.codes.get(username, {})
        if codes.get(code_sha256) is not False:
            return False
        codes[code_sha256] = True
        return True

    async def recovery_codes_left(self, username):
        return sum(1 for used in self.codes.get(username, {}).values() if not used)

    async def reserve_attempt(self, username):
        now = self.clock()
        a = self.attempts.setdefault(username, {"window_start": now, "window_count": 0, "day_start": now,
                                                "day_count": 0, "locked_until": None})
        if a["locked_until"] is not None and a["locked_until"] > now:
            return "locked"
        if a["window_start"] > now - WINDOW and a["window_count"] >= WINDOW_LIMIT:
            return "rate_limited"
        if a["window_start"] <= now - WINDOW:
            a["window_start"], a["window_count"] = now, 0
        if a["day_start"] <= now - DAY:
            a["day_start"], a["day_count"] = now, 0
        a["window_count"] += 1
        a["day_count"] += 1
        a["locked_until"] = None
        return "ok"

    async def record_failure(self, username):
        a = self.attempts.get(username)
        if a and a["day_count"] >= DAY_LIMIT and a["locked_until"] is None:
            a["locked_until"] = self.clock() + DAY
            return True
        return False

    async def clear_attempts(self, username):
        self.attempts.pop(username, None)

    async def use_challenge(self, jti, username):
        if jti in self.challenges:
            return False
        self.challenges.add(jti)
        return True

    # ── test helpers ──
    def enrol(self, username, secret, last_step=None, version=1):
        """An account that finished enrolment earlier."""
        self.rows[username] = {"username": username, "secret_enc": mfa.encrypt_secret(secret), "pending_nonce": None,
                               "confirmed_at": "2026-12-01T00:00:00Z", "last_step": last_step,
                               "session_version": version, "reset_at": None}
