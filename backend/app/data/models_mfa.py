"""Two-factor sign-in storage (app/services/mfa.py): four new tables and their store.

    staff_mfa                  one row per staff username: secret_enc (the TOTP secret, Fernet-encrypted under
                               MFA_ENCRYPTION_KEY; never stored in the clear; empty once disabled or reset),
                               pending_nonce (names the latest enrolment start; confirm must quote it),
                               confirmed_at (set = enrolled), last_step (the last accepted TOTP step, so a code is
                               accepted once), session_version (goes up on enrolment, disable and admin reset; a
                               session token carrying an older one is refused), reset_at / reset_by (an admin reset,
                               so the next sign-in leads to enrolment), created_at
    staff_mfa_recovery_codes   one row per recovery code: its sha256 only, and used_at, set by a conditional
                               update so a code is used once
    staff_mfa_attempts         code attempts per username, kept in the database so a deploy does not reset them:
                               a 5-minute window (5 attempts) and a 24-hour window (20 failures lock the account's
                               code step until locked_until, 24 hours later, or an admin reset)
    staff_mfa_challenges       the id (jti) of every sign-in challenge already used, so a challenge works once;
                               rows older than a day are deleted as new ones arrive

New tables only (create_all at init_db); no existing table or row changes. Defined on the shared Base, so importing
this module before init_db() creates them (app.routers.mfa imports it, and main.py imports that router).
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import BigInteger, Column, DateTime, Index, Integer, String, Text, delete, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.data.models_pg import Base

WINDOW = timedelta(minutes=5)
WINDOW_LIMIT = 5
DAY = timedelta(hours=24)
DAY_LIMIT = 20


class StaffMfa(Base):
    __tablename__ = "staff_mfa"
    username = Column(String(254), primary_key=True)
    secret_enc = Column(Text)
    pending_nonce = Column(String(64))
    confirmed_at = Column(DateTime(timezone=True))
    last_step = Column(BigInteger)
    session_version = Column(Integer, nullable=False, default=0, server_default="0")
    reset_at = Column(DateTime(timezone=True))
    reset_by = Column(String(254))
    created_at = Column(DateTime(timezone=True), nullable=False)


class StaffMfaRecoveryCode(Base):
    __tablename__ = "staff_mfa_recovery_codes"
    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(254), nullable=False)
    code_sha256 = Column(String(64), nullable=False, unique=True)
    used_at = Column(DateTime(timezone=True))

    __table_args__ = (Index("ix_staff_mfa_recovery_user", "username"),)


class StaffMfaAttempts(Base):
    __tablename__ = "staff_mfa_attempts"
    username = Column(String(254), primary_key=True)
    window_start = Column(DateTime(timezone=True), nullable=False)
    window_count = Column(Integer, nullable=False, default=0)
    day_start = Column(DateTime(timezone=True), nullable=False)
    day_count = Column(Integer, nullable=False, default=0)
    locked_until = Column(DateTime(timezone=True))


class StaffMfaChallenge(Base):
    __tablename__ = "staff_mfa_challenges"
    jti = Column(String(64), primary_key=True)
    username = Column(String(254), nullable=False)
    used_at = Column(DateTime(timezone=True), nullable=False)

    __table_args__ = (Index("ix_staff_mfa_challenges_used", "used_at"),)


def _session():
    from app.data.database_pg import get_session
    return get_session()


def _now(now: datetime | None) -> datetime:
    return now or datetime.now(UTC)


class SqlMfaStore:
    """What app.routers.mfa needs from storage. Every method is one short transaction."""

    async def get(self, username: str) -> dict | None:
        async with _session() as session:
            row = await session.get(StaffMfa, username)
            if row is None:
                return None
            return {"username": row.username, "secret_enc": row.secret_enc, "pending_nonce": row.pending_nonce,
                    "confirmed_at": row.confirmed_at, "last_step": row.last_step,
                    "session_version": row.session_version or 0, "reset_at": row.reset_at}

    async def session_version(self, username: str) -> int:
        async with _session() as session:
            v = (await session.execute(select(StaffMfa.session_version)
                                       .where(StaffMfa.username == username))).scalar()
            return int(v or 0)

    async def start(self, username: str, secret_enc: str, nonce: str) -> bool:
        """Store a new pending secret under `nonce` (replacing an older pending one) in one statement, so two
        starts at once cannot collide. False if the account is already enrolled."""
        now = datetime.now(UTC)
        stmt = pg_insert(StaffMfa).values(username=username, secret_enc=secret_enc, pending_nonce=nonce,
                                          created_at=now, session_version=0)
        stmt = stmt.on_conflict_do_update(
            index_elements=["username"],
            set_={"secret_enc": secret_enc, "pending_nonce": nonce, "last_step": None, "created_at": now},
            where=StaffMfa.confirmed_at.is_(None)).returning(StaffMfa.username)
        async with _session() as session:
            return (await session.execute(stmt)).first() is not None

    async def confirm(self, username: str, nonce: str, step: int, code_hashes: list[str]) -> int | None:
        """Turn on the pending enrolment named by `nonce` and store its recovery code digests. The new session
        version, or None if that enrolment is not the latest pending one."""
        async with _session() as session:
            row = (await session.execute(
                update(StaffMfa).where(StaffMfa.username == username, StaffMfa.confirmed_at.is_(None),
                                       StaffMfa.pending_nonce == nonce, StaffMfa.secret_enc.is_not(None))
                .values(confirmed_at=datetime.now(UTC), last_step=step, pending_nonce=None, reset_at=None,
                        reset_by=None, session_version=StaffMfa.session_version + 1)
                .returning(StaffMfa.session_version))).first()
            if row is None:
                return None
            await session.execute(delete(StaffMfaRecoveryCode).where(StaffMfaRecoveryCode.username == username))
            session.add_all([StaffMfaRecoveryCode(username=username, code_sha256=h) for h in code_hashes])
            return int(row[0])

    async def _turn_off(self, username: str, reset_by: str | None) -> int | None:
        values = {"secret_enc": None, "pending_nonce": None, "confirmed_at": None, "last_step": None,
                  "session_version": StaffMfa.session_version + 1}
        if reset_by:
            values.update(reset_at=datetime.now(UTC), reset_by=reset_by)
        async with _session() as session:
            row = (await session.execute(update(StaffMfa).where(StaffMfa.username == username).values(**values)
                                         .returning(StaffMfa.session_version))).first()
            if row is None:
                return None
            await session.execute(delete(StaffMfaRecoveryCode).where(StaffMfaRecoveryCode.username == username))
            await session.execute(delete(StaffMfaAttempts).where(StaffMfaAttempts.username == username))
            return int(row[0])

    async def disable(self, username: str) -> int | None:
        """Turn two-factor off (the row stays, so its session version keeps counting). The new session version."""
        return await self._turn_off(username, None)

    async def admin_reset(self, username: str, admin: str) -> int | None:
        """An admin's reset: off, attempts and lockout cleared, the next sign-in leads to enrolment. None when the
        account never had a two-factor row."""
        return await self._turn_off(username, admin)

    async def use_step(self, username: str, step: int) -> bool:
        """Record an accepted TOTP step; False if this step (or a later one) was already used."""
        async with _session() as session:
            done = await session.execute(
                update(StaffMfa).where(StaffMfa.username == username, StaffMfa.confirmed_at.is_not(None),
                                       (StaffMfa.last_step.is_(None)) | (StaffMfa.last_step < step))
                .values(last_step=step).returning(StaffMfa.username))
            return done.first() is not None

    async def has_recovery_code(self, username: str, code_sha256: str) -> bool:
        async with _session() as session:
            row = await session.execute(select(StaffMfaRecoveryCode.id).where(
                StaffMfaRecoveryCode.username == username, StaffMfaRecoveryCode.code_sha256 == code_sha256,
                StaffMfaRecoveryCode.used_at.is_(None)))
            return row.first() is not None

    async def use_recovery_code(self, username: str, code_sha256: str) -> bool:
        """Spend one unused recovery code of this account; False if there is none with this digest."""
        async with _session() as session:
            done = await session.execute(
                update(StaffMfaRecoveryCode)
                .where(StaffMfaRecoveryCode.username == username, StaffMfaRecoveryCode.code_sha256 == code_sha256,
                       StaffMfaRecoveryCode.used_at.is_(None))
                .values(used_at=datetime.now(UTC)).returning(StaffMfaRecoveryCode.id))
            return done.first() is not None

    async def recovery_codes_left(self, username: str) -> int:
        async with _session() as session:
            rows = await session.execute(select(StaffMfaRecoveryCode.id).where(
                StaffMfaRecoveryCode.username == username, StaffMfaRecoveryCode.used_at.is_(None)))
            return len(rows.all())

    async def reserve_attempt(self, username: str, now: datetime | None = None) -> str:
        """Count one code attempt before the code is checked, atomically: "ok", "rate_limited" (5 in the current
        5-minute window) or "locked" (locked_until in the future). A single UPDATE takes the row lock, so
        concurrent attempts are counted one by one and the sixth and later are refused."""
        now = _now(now)
        async with _session() as session:
            await session.execute(pg_insert(StaffMfaAttempts).values(
                username=username, window_start=now, window_count=0, day_start=now, day_count=0)
                .on_conflict_do_nothing(index_elements=["username"]))
            row = (await session.execute(text("""
                UPDATE staff_mfa_attempts SET
                    window_count = CASE WHEN window_start <= :wcut THEN 1 ELSE window_count + 1 END,
                    window_start = CASE WHEN window_start <= :wcut THEN :now ELSE window_start END,
                    day_count = CASE WHEN day_start <= :dcut THEN 1 ELSE day_count + 1 END,
                    day_start = CASE WHEN day_start <= :dcut THEN :now ELSE day_start END,
                    locked_until = NULL
                WHERE username = :u AND (locked_until IS NULL OR locked_until <= :now)
                  AND (window_start <= :wcut OR window_count < :wlimit)
                RETURNING window_count"""), {"u": username, "now": now, "wcut": now - WINDOW, "dcut": now - DAY,
                                             "wlimit": WINDOW_LIMIT})).first()
            if row is not None:
                return "ok"
            locked = (await session.execute(select(StaffMfaAttempts.locked_until)
                                            .where(StaffMfaAttempts.username == username))).scalar()
            return "locked" if locked is not None and locked > now else "rate_limited"

    async def record_failure(self, username: str, now: datetime | None = None) -> bool:
        """After a wrong code (already counted by reserve_attempt): True when this failure locks the account, the
        20th in its 24-hour window; the lock lasts 24 hours."""
        now = _now(now)
        async with _session() as session:
            row = (await session.execute(
                update(StaffMfaAttempts).where(StaffMfaAttempts.username == username,
                                               StaffMfaAttempts.day_count >= DAY_LIMIT,
                                               StaffMfaAttempts.locked_until.is_(None))
                .values(locked_until=now + DAY).returning(StaffMfaAttempts.username))).first()
            return row is not None

    async def clear_attempts(self, username: str) -> None:
        """A right code clears the counts, as a right password clears the login failures."""
        async with _session() as session:
            await session.execute(delete(StaffMfaAttempts).where(StaffMfaAttempts.username == username))

    async def use_challenge(self, jti: str, username: str, now: datetime | None = None) -> bool:
        """Mark a sign-in challenge used; False if it was used before."""
        now = _now(now)
        async with _session() as session:
            await session.execute(delete(StaffMfaChallenge).where(StaffMfaChallenge.used_at < now - DAY))
            row = (await session.execute(pg_insert(StaffMfaChallenge).values(jti=jti, username=username, used_at=now)
                                         .on_conflict_do_nothing(index_elements=["jti"])
                                         .returning(StaffMfaChallenge.jti))).first()
            return row is not None
