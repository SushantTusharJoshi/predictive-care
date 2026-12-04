"""Staff invitations: the staff_invites and staff_accounts tables, their Postgres stores and the staff login lookup.

    staff_invites   one row per emailed invite; only the sha256 of the token is stored. accepted_at and
                    revoked_at are set by conditional updates, so an invite is used or revoked once.
    staff_accounts  username (the invited email, lowercased), role (physician, nurse, pharmacist or
                    coordinator, CHECK constrained), bcrypt password_hash (the shared CryptContext in
                    app.services.auth), created_at, invited_by (the admin username), token_version (a
                    password reset increments it; a token with an older version is refused)
    care_team_requests  one row per (invite, patient) of a care team copied with same_team_as: held until a
                    physician on that patient's care team confirms (care_team row added) or declines (L-9)

Defined on the shared Base, so importing this module before init_db() makes create_all create both tables
(app.routers.staff_invites imports it, and main.py imports that router).
"""
from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from app.data.models_pg import Base, CareTeam, Patient, PatientAccount
from app.services.staff_invites import (
    DECISION_CONFIRMED,
    DECISION_DECLINED,
    INVITABLE_ROLES,
    AccountExists,
    HeldTeam,
    InviteRecord,
    TeamRequest,
)

logger = logging.getLogger(__name__)

_ROLE_CHECK = "role IN (" + ", ".join(f"'{r}'" for r in INVITABLE_ROLES) + ")"


class StaffInvite(Base):
    __tablename__ = "staff_invites"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = Column(String(254), nullable=False)
    role = Column(String(30), nullable=False)
    token_sha256 = Column(String(64), nullable=False, unique=True)
    invited_by = Column(String(100), nullable=False)
    care_team_mrns = Column(JSON, nullable=False, default=list)
    same_team_as = Column(String(254))
    created_at = Column(DateTime(timezone=True), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    accepted_at = Column(DateTime(timezone=True))
    revoked_at = Column(DateTime(timezone=True))

    __table_args__ = (Index("ix_staff_invites_email", "email"), Index("ix_staff_invites_created", "created_at"),
                      CheckConstraint(_ROLE_CHECK, name="ck_staff_invites_role"))


class StaffAccount(Base):
    __tablename__ = "staff_accounts"
    username = Column(String(254), primary_key=True)
    role = Column(String(30), nullable=False)
    password_hash = Column(String(255), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    invited_by = Column(String(100))
    token_version = Column(Integer, nullable=False, default=0, server_default="0")

    __table_args__ = (CheckConstraint(_ROLE_CHECK, name="ck_staff_accounts_role"),)


class CareTeamRequest(Base):
    __tablename__ = "care_team_requests"
    invite_id = Column(UUID(as_uuid=True), primary_key=True)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), primary_key=True)
    staff_username = Column(String(254), nullable=False)
    staff_role = Column(String(30), nullable=False)
    source_username = Column(String(254), nullable=False)
    invited_by = Column(String(100), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False)
    decided_at = Column(DateTime(timezone=True))
    decided_by = Column(String(254))
    decision = Column(String(10))

    __table_args__ = (Index("ix_care_team_requests_staff", "staff_username"),
                      CheckConstraint(f"decision IN ('{DECISION_CONFIRMED}', '{DECISION_DECLINED}')",
                                      name="ck_care_team_requests_decision"))


def _record(row: StaffInvite) -> InviteRecord:
    return InviteRecord(id=str(row.id), email=row.email, role=row.role, token_sha256=row.token_sha256,
                        invited_by=row.invited_by, created_at=row.created_at, expires_at=row.expires_at,
                        care_team_mrns=list(row.care_team_mrns or []), same_team_as=row.same_team_as,
                        accepted_at=row.accepted_at, revoked_at=row.revoked_at)


def _pending(at: datetime):
    return (StaffInvite.accepted_at.is_(None), StaffInvite.revoked_at.is_(None), StaffInvite.expires_at > at)


class SqlInviteStore:
    async def add(self, record: InviteRecord) -> None:
        from app.data.database_pg import get_session

        async with get_session() as session:
            session.add(StaffInvite(
                id=uuid.UUID(record.id), email=record.email, role=record.role, token_sha256=record.token_sha256,
                invited_by=record.invited_by, care_team_mrns=list(record.care_team_mrns),
                same_team_as=record.same_team_as, created_at=record.created_at, expires_at=record.expires_at))

    async def get(self, invite_id: str) -> InviteRecord | None:
        from app.data.database_pg import get_session

        async with get_session() as session:
            row = await session.get(StaffInvite, uuid.UUID(str(invite_id)))
            return _record(row) if row else None

    async def get_by_hash(self, token_sha256: str) -> InviteRecord | None:
        from app.data.database_pg import get_session

        async with get_session() as session:
            row = (await session.execute(
                select(StaffInvite).where(StaffInvite.token_sha256 == token_sha256))).scalar_one_or_none()
            return _record(row) if row else None

    async def list_recent(self, limit: int) -> list[InviteRecord]:
        from app.data.database_pg import get_session

        async with get_session() as session:
            rows = (await session.execute(
                select(StaffInvite).order_by(StaffInvite.created_at.desc()).limit(limit))).scalars()
            return [_record(r) for r in rows]

    async def has_pending(self, email: str, now: datetime) -> bool:
        from app.data.database_pg import get_session

        async with get_session() as session:
            row = await session.execute(select(StaffInvite.id).where(StaffInvite.email == email, *_pending(now))
                                        .limit(1))
            return row.first() is not None

    async def _set_once(self, invite_id: str, at: datetime, column: str) -> bool:
        from app.data.database_pg import get_session

        async with get_session() as session:
            result = await session.execute(
                update(StaffInvite).where(StaffInvite.id == uuid.UUID(str(invite_id)), *_pending(at))
                .values(**{column: at}))
            return result.rowcount == 1

    async def mark_accepted(self, invite_id: str, at: datetime) -> bool:
        return await self._set_once(invite_id, at, "accepted_at")

    async def mark_revoked(self, invite_id: str, at: datetime) -> bool:
        return await self._set_once(invite_id, at, "revoked_at")


class SqlStaffDirectory:
    """staff_accounts, care_team and patients on Postgres. Configured logins come from app.services.auth.USERS."""

    async def account_exists(self, email: str) -> bool:
        from app.data.database_pg import get_session
        from app.services.auth import USERS

        address = email.strip().lower()
        if address in {u.lower() for u in USERS}:
            return True
        async with get_session() as session:
            staff = await session.execute(select(StaffAccount.username).where(StaffAccount.username == address))
            if staff.first() is not None:
                return True
            # a caregiver login (FR-3.3.5) too: the login checks staff accounts first, so it would be shadowed
            from app.data.models_caregivers import CaregiverAccount
            carer = await session.execute(select(CaregiverAccount.username).where(CaregiverAccount.username == address))
            if carer.first() is not None:
                return True
            patient = await session.execute(select(PatientAccount.username).where(
                or_(PatientAccount.email == address, PatientAccount.username == address)).limit(1))
            return patient.first() is not None

    async def staff_role(self, username: str) -> str | None:
        from app.data.database_pg import get_session
        from app.services.auth import USERS

        name = (username or "").strip()
        if name in USERS:
            return USERS[name]["role"]
        async with get_session() as session:
            return (await session.execute(
                select(StaffAccount.role).where(StaffAccount.username == name.lower()))).scalar()

    async def team_of(self, username: str) -> list[str]:
        from app.data.database_pg import get_session

        async with get_session() as session:
            rows = await session.execute(select(CareTeam.patient_id).where(CareTeam.staff_username == username))
            return [str(p) for p in rows.scalars()]

    async def patient_id_for_mrn(self, mrn: str) -> str | None:
        from app.data import database_pg as db

        return await db.patient_id_for_mrn(mrn)

    async def create_account(self, username: str, role: str, password_hash: str, invited_by: str,
                             patient_ids: list[str], held: HeldTeam | None = None) -> None:
        from app.data.database_pg import get_session

        now = datetime.now(UTC)
        try:
            async with get_session() as session:
                session.add(StaffAccount(username=username, role=role, password_hash=password_hash,
                                         invited_by=invited_by, created_at=now))
                for pid in patient_ids:
                    session.add(CareTeam(patient_id=uuid.UUID(pid), staff_username=username, role=role))
                for pid in (held.patient_ids if held else []):
                    session.add(CareTeamRequest(invite_id=uuid.UUID(held.invite_id), patient_id=uuid.UUID(pid),
                                                staff_username=username, staff_role=role,
                                                source_username=held.source, invited_by=invited_by,
                                                created_at=now))
                await session.flush()
        except IntegrityError:
            raise AccountExists() from None

    async def requests_for_physician(self, physician: str) -> list[TeamRequest]:
        from app.data.database_pg import get_session

        on_team = select(CareTeam.patient_id).where(CareTeam.staff_username == physician)
        async with get_session() as session:
            rows = (await session.execute(
                select(CareTeamRequest, Patient.mrn).join(Patient, Patient.patient_id == CareTeamRequest.patient_id)
                .where(CareTeamRequest.decided_at.is_(None), CareTeamRequest.staff_username != physician,
                       CareTeamRequest.patient_id.in_(on_team))
                .order_by(CareTeamRequest.created_at))).all()
        out: dict[str, TeamRequest] = {}
        for req, mrn in rows:
            key = str(req.invite_id)
            if key not in out:
                out[key] = TeamRequest(invite_id=key, staff_username=req.staff_username, staff_role=req.staff_role,
                                       source_username=req.source_username, invited_by=req.invited_by,
                                       created_at=req.created_at, mrns=[])
            out[key].mrns.append(mrn or "")
        return list(out.values())

    async def decide_requests(self, invite_id: str, physician: str, decision: str, at: datetime) -> list[str]:
        from app.data.database_pg import get_session

        on_team = select(CareTeam.patient_id).where(CareTeam.staff_username == physician)
        async with get_session() as session:
            # conditional update: a row is decided once, by a physician on that patient's team, never by the
            # account it was held for
            decided = (await session.execute(
                update(CareTeamRequest)
                .where(CareTeamRequest.invite_id == uuid.UUID(invite_id), CareTeamRequest.decided_at.is_(None),
                       CareTeamRequest.staff_username != physician, CareTeamRequest.patient_id.in_(on_team))
                .values(decided_at=at, decided_by=physician, decision=decision)
                .returning(CareTeamRequest.patient_id, CareTeamRequest.staff_username, CareTeamRequest.staff_role)
            )).all()
            if decision == DECISION_CONFIRMED and decided:
                await session.execute(pg_insert(CareTeam).values(
                    [{"patient_id": pid, "staff_username": user, "role": role} for pid, user, role in decided])
                    .on_conflict_do_nothing())
            return [str(pid) for pid, _, _ in decided]

    async def request_counts(self, invite_ids: list[str]) -> dict[str, dict[str, int]]:
        from app.data.database_pg import get_session

        ids = [uuid.UUID(i) for i in invite_ids]
        async with get_session() as session:
            rows = (await session.execute(
                select(CareTeamRequest.invite_id, CareTeamRequest.decision, func.count())
                .where(CareTeamRequest.invite_id.in_(ids))
                .group_by(CareTeamRequest.invite_id, CareTeamRequest.decision))).all()
        out: dict[str, dict[str, int]] = {}
        for invite_id, decision, n in rows:
            counts = out.setdefault(str(invite_id), {"pending": 0, DECISION_CONFIRMED: 0, DECISION_DECLINED: 0})
            counts[decision or "pending"] += n
        return out


class SqlStaffCredentials:
    """Password reset (app.services.password_reset.CredentialStore) for invited staff in staff_accounts only.

    Demo logins (app.services.auth.USERS) are never found, and no query reads or writes patient_accounts.
    """

    async def find_reset_account(self, email: str) -> str | None:
        from app.data.database_pg import get_session
        from app.services.auth import USERS

        address = (email or "").strip().lower()
        if "@" not in address or len(address) > 254 or address in {u.lower() for u in USERS}:
            return None
        async with get_session() as session:
            return (await session.execute(select(StaffAccount.username).where(
                StaffAccount.username == address, StaffAccount.password_hash.is_not(None)))).scalar()

    async def update_password_hash(self, username: str, password_hash: str) -> bool:
        from app.data.database_pg import get_session
        from app.services.auth import USERS

        if (username or "").lower() in {u.lower() for u in USERS}:
            return False
        async with get_session() as session:
            # a new token version: every token issued before the reset is refused from now on
            res = await session.execute(update(StaffAccount).where(StaffAccount.username == username)
                                        .values(password_hash=password_hash,
                                                token_version=StaffAccount.token_version + 1))
            return (res.rowcount or 0) > 0


def lookup_staff_login(username: str) -> dict | None:
    """Sync lookup for auth.authenticate: the invited staff account behind an email, or None.

    Only names with an @ reach the database. Any database error is logged and treated as no account.
    """
    address = (username or "").strip().lower()
    if "@" not in address or len(address) > 254:
        return None
    try:
        from app.data.database_pg import get_sync_session_factory

        with get_sync_session_factory()() as session:
            row = session.execute(select(StaffAccount.role, StaffAccount.password_hash, StaffAccount.token_version)
                                  .where(StaffAccount.username == address)).first()
    except Exception as exc:  # a login must fail closed, never 500
        logger.warning("staff login lookup failed error=%s", type(exc).__name__)
        return None
    if row is None:
        return None
    return {"username": address, "role": row[0], "password_hash": row[1], "name": str(row[0]).capitalize(),
            "token_version": row[2] or 0}
