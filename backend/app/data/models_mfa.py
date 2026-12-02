"""Two-factor sign-in storage (app/services/mfa.py): the staff_mfa and staff_mfa_recovery_codes tables and their store.

    staff_mfa                  one row per staff username: secret_enc (the TOTP secret, Fernet-encrypted under
                               MFA_ENCRYPTION_KEY; never stored in the clear), confirmed_at (empty while enrolment
                               waits for its first code; set = enrolled), last_step (the last accepted TOTP step,
                               so a code is accepted once), created_at
    staff_mfa_recovery_codes   one row per recovery code: its sha256 only, and used_at, set by a conditional
                               update so a code is used once

New tables only (create_all at init_db); no existing table or row changes. Defined on the shared Base, so importing
this module before init_db() creates them (app.routers.mfa imports it, and main.py imports that router).
"""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import BigInteger, Column, DateTime, Index, Integer, String, Text, delete, or_, select, update

from app.data.models_pg import Base


class StaffMfa(Base):
    __tablename__ = "staff_mfa"
    username = Column(String(254), primary_key=True)
    secret_enc = Column(Text, nullable=False)
    confirmed_at = Column(DateTime(timezone=True))
    last_step = Column(BigInteger)
    created_at = Column(DateTime(timezone=True), nullable=False)


class StaffMfaRecoveryCode(Base):
    __tablename__ = "staff_mfa_recovery_codes"
    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(254), nullable=False)
    code_sha256 = Column(String(64), nullable=False, unique=True)
    used_at = Column(DateTime(timezone=True))

    __table_args__ = (Index("ix_staff_mfa_recovery_user", "username"),)


class SqlMfaStore:
    """What app.routers.mfa needs from storage. Every method is one short transaction."""

    async def get(self, username: str) -> dict | None:
        from app.data.database_pg import get_session

        async with get_session() as session:
            row = await session.get(StaffMfa, username)
            if row is None:
                return None
            return {"username": row.username, "secret_enc": row.secret_enc, "confirmed_at": row.confirmed_at,
                    "last_step": row.last_step}

    async def start(self, username: str, secret_enc: str) -> bool:
        """Store a new pending secret (replacing an older pending one). False if the account is already enrolled."""
        from app.data.database_pg import get_session

        async with get_session() as session:
            row = await session.get(StaffMfa, username, with_for_update=True)
            if row is not None and row.confirmed_at is not None:
                return False
            if row is None:
                session.add(StaffMfa(username=username, secret_enc=secret_enc, created_at=datetime.now(UTC)))
            else:
                row.secret_enc, row.last_step, row.created_at = secret_enc, None, datetime.now(UTC)
            return True

    async def confirm(self, username: str, step: int, code_hashes: list[str]) -> bool:
        """Mark a pending enrolment confirmed and store its recovery code digests. False if it was not pending."""
        from app.data.database_pg import get_session

        async with get_session() as session:
            done = await session.execute(
                update(StaffMfa).where(StaffMfa.username == username, StaffMfa.confirmed_at.is_(None))
                .values(confirmed_at=datetime.now(UTC), last_step=step))
            if done.rowcount != 1:
                return False
            await session.execute(delete(StaffMfaRecoveryCode).where(StaffMfaRecoveryCode.username == username))
            session.add_all([StaffMfaRecoveryCode(username=username, code_sha256=h) for h in code_hashes])
            return True

    async def use_step(self, username: str, step: int) -> bool:
        """Record an accepted TOTP step; False if this step (or a later one) was already used."""
        from app.data.database_pg import get_session

        async with get_session() as session:
            done = await session.execute(
                update(StaffMfa).where(StaffMfa.username == username, StaffMfa.confirmed_at.is_not(None),
                                       or_(StaffMfa.last_step.is_(None), StaffMfa.last_step < step))
                .values(last_step=step))
            return done.rowcount == 1

    async def use_recovery_code(self, username: str, code_sha256: str) -> bool:
        """Spend one unused recovery code of this account; False if there is none with this digest."""
        from app.data.database_pg import get_session

        async with get_session() as session:
            done = await session.execute(
                update(StaffMfaRecoveryCode)
                .where(StaffMfaRecoveryCode.username == username, StaffMfaRecoveryCode.code_sha256 == code_sha256,
                       StaffMfaRecoveryCode.used_at.is_(None))
                .values(used_at=datetime.now(UTC)))
            return done.rowcount == 1

    async def recovery_codes_left(self, username: str) -> int:
        from app.data.database_pg import get_session

        async with get_session() as session:
            rows = await session.execute(select(StaffMfaRecoveryCode.id).where(
                StaffMfaRecoveryCode.username == username, StaffMfaRecoveryCode.used_at.is_(None)))
            return len(rows.all())
