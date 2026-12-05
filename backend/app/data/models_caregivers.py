"""FR-3.3.5 caregiver portal tables, their Postgres store and the caregiver login lookup. Additive tables only.

    caregiver_accounts  username (the invited email, lowercased), bcrypt password_hash (the shared CryptContext in
                        app.services.auth), token_version, created_at. Created when a caregiver first accepts.
    caregiver_links     the consent record: one row per invitation a patient sends. Only the sha256 of the token is
                        stored. accepted_at (with caregiver_username) and revoked_at are set by conditional updates,
                        so a link is accepted or revoked once. A link is active while accepted and not revoked.
                        revoked_by_role is "patient", "admin" or "caregiver" (a caregiver ending its own link).

SqlCaregiverCredentials is the caregiver part of password reset (app.services.password_reset.AccountCredentials).

Defined on the shared Base, so importing this module before init_db() makes create_all create both tables
(app.routers.caregivers imports it, and main.py imports that router).
"""
from __future__ import annotations

import logging
import secrets
import uuid
from datetime import date, datetime, timedelta

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.exc import IntegrityError

from app.data.models_pg import Base, Patient, PatientAccount
from app.services.caregivers import AccountExists, LinkRecord
from app.services.onboarding import hash_token

logger = logging.getLogger(__name__)


class CaregiverAccount(Base):
    __tablename__ = "caregiver_accounts"
    username = Column(String(254), primary_key=True)
    password_hash = Column(String(255), nullable=False)
    token_version = Column(Integer, nullable=False, server_default="0")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class CaregiverLink(Base):
    __tablename__ = "caregiver_links"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    email = Column(String(254), nullable=False)
    token_sha256 = Column(String(64), nullable=False, unique=True)
    invited_by = Column(String(254), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    accepted_at = Column(DateTime(timezone=True))
    caregiver_username = Column(String(254))
    revoked_at = Column(DateTime(timezone=True))
    revoked_by_role = Column(String(20))
    __table_args__ = (Index("ix_caregiver_links_caregiver", "caregiver_username"),
                      Index("ix_caregiver_links_patient", "patient_id"))


def _record(row: CaregiverLink, mrn: str | None = None) -> LinkRecord:
    return LinkRecord(id=str(row.id), patient_id=str(row.patient_id), email=row.email,
                      token_sha256=row.token_sha256, invited_by=row.invited_by, created_at=row.created_at,
                      expires_at=row.expires_at, accepted_at=row.accepted_at,
                      caregiver_username=row.caregiver_username, revoked_at=row.revoked_at,
                      revoked_by_role=row.revoked_by_role, mrn=mrn)


def _uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def _active():
    return (CaregiverLink.accepted_at.is_not(None), CaregiverLink.revoked_at.is_(None))


class SqlCaregiverStore:
    """caregiver_links and caregiver_accounts on Postgres; other logins come from app.services.auth.USERS."""

    async def add(self, record: LinkRecord) -> None:
        from app.data.database_pg import get_session

        async with get_session() as session:
            session.add(CaregiverLink(
                id=uuid.UUID(record.id), patient_id=uuid.UUID(record.patient_id), email=record.email,
                token_sha256=record.token_sha256, invited_by=record.invited_by, created_at=record.created_at,
                expires_at=record.expires_at, accepted_at=record.accepted_at,
                caregiver_username=record.caregiver_username))

    async def get(self, link_id: str) -> LinkRecord | None:
        from app.data.database_pg import get_session

        lid = _uuid(link_id)
        if lid is None:
            return None
        async with get_session() as session:
            row = await session.get(CaregiverLink, lid)
            return _record(row) if row else None

    async def get_by_hash(self, token_sha256: str) -> LinkRecord | None:
        from app.data.database_pg import get_session

        async with get_session() as session:
            row = (await session.execute(
                select(CaregiverLink).where(CaregiverLink.token_sha256 == token_sha256))).scalar_one_or_none()
            return _record(row) if row else None

    async def for_patient(self, patient_id: str) -> list[LinkRecord]:
        from app.data.database_pg import get_session

        async with get_session() as session:
            rows = (await session.execute(select(CaregiverLink).where(CaregiverLink.patient_id == uuid.UUID(patient_id))
                                          .order_by(CaregiverLink.created_at.desc()))).scalars()
            return [_record(r) for r in rows]

    async def recent(self, limit: int) -> list[LinkRecord]:
        from app.data.database_pg import get_session

        async with get_session() as session:
            rows = await session.execute(select(CaregiverLink, Patient.mrn)
                                         .join(Patient, Patient.patient_id == CaregiverLink.patient_id)
                                         .order_by(CaregiverLink.created_at.desc()).limit(limit))
            return [_record(r, mrn) for r, mrn in rows]

    async def active_patients(self, caregiver: str) -> list[dict]:
        from app.data.database_pg import get_session

        async with get_session() as session:
            rows = await session.execute(
                select(CaregiverLink.id, CaregiverLink.patient_id, Patient.first_name)
                .join(Patient, Patient.patient_id == CaregiverLink.patient_id)
                .where(CaregiverLink.caregiver_username == caregiver, *_active())
                .order_by(CaregiverLink.accepted_at))
            return [{"link_id": str(i), "patient_id": str(p), "first_name": f} for i, p, f in rows]

    async def is_linked(self, caregiver: str, patient_id: str) -> bool:
        from app.data.database_pg import get_session

        pid = _uuid(patient_id)
        if pid is None:
            return False
        async with get_session() as session:
            row = await session.execute(select(CaregiverLink.id).where(
                CaregiverLink.caregiver_username == caregiver, CaregiverLink.patient_id == pid, *_active()).limit(1))
            return row.first() is not None

    async def open_count(self, patient_id: str, now: datetime) -> int:
        """Links of this patient that are active or still pending (not expired, not revoked)."""
        from app.data.database_pg import get_session

        async with get_session() as session:
            return (await session.execute(select(func.count()).select_from(CaregiverLink).where(
                CaregiverLink.patient_id == uuid.UUID(patient_id), CaregiverLink.revoked_at.is_(None),
                or_(CaregiverLink.accepted_at.is_not(None), CaregiverLink.expires_at > now)))).scalar() or 0

    async def has_open(self, patient_id: str, email: str, now: datetime) -> bool:
        from app.data.database_pg import get_session

        async with get_session() as session:
            row = await session.execute(select(CaregiverLink.id).where(
                CaregiverLink.patient_id == uuid.UUID(patient_id), CaregiverLink.email == email,
                CaregiverLink.revoked_at.is_(None),
                or_(CaregiverLink.accepted_at.is_not(None), CaregiverLink.expires_at > now)).limit(1))
            return row.first() is not None

    async def other_login_exists(self, email: str) -> bool:
        """A login that is not a caregiver account uses this address: a configured, staff or patient account."""
        from app.data.database_pg import get_session
        from app.data.models_staff import StaffAccount
        from app.services.auth import USERS

        address = email.strip().lower()
        if address in {u.lower() for u in USERS}:
            return True
        async with get_session() as session:
            staff = await session.execute(select(StaffAccount.username).where(StaffAccount.username == address))
            if staff.first() is not None:
                return True
            patient = await session.execute(select(PatientAccount.username).where(
                or_(PatientAccount.email == address, PatientAccount.username == address)).limit(1))
            return patient.first() is not None

    async def account(self, username: str) -> dict | None:
        from app.data.database_pg import get_session

        async with get_session() as session:
            row = (await session.execute(select(CaregiverAccount.username, CaregiverAccount.password_hash)
                                         .where(CaregiverAccount.username == username))).first()
            return {"username": row[0], "password_hash": row[1]} if row else None

    async def accept(self, link_id: str, at: datetime, username: str, new_password_hash: str | None) -> bool:
        """Mark a pending link accepted for `username` and, with new_password_hash, create the account, in one
        transaction. False when the link was no longer pending. Raises AccountExists on a duplicate account."""
        from app.data.database_pg import get_session

        try:
            async with get_session() as session:
                result = await session.execute(
                    update(CaregiverLink).where(CaregiverLink.id == uuid.UUID(link_id),
                                                CaregiverLink.accepted_at.is_(None),
                                                CaregiverLink.revoked_at.is_(None), CaregiverLink.expires_at > at)
                    .values(accepted_at=at, caregiver_username=username))
                if result.rowcount != 1:
                    await session.rollback()
                    return False
                if new_password_hash is not None:
                    session.add(CaregiverAccount(username=username, password_hash=new_password_hash))
                    await session.flush()
        except IntegrityError:
            raise AccountExists() from None
        return True

    async def revoke(self, link_id: str, at: datetime, by_role: str, patient_id: str | None = None,
                     caregiver: str | None = None) -> LinkRecord | None:
        """Set revoked_at on a link that is not revoked yet (of this patient, or accepted by this caregiver, when
        given). The record, or None."""
        from app.data.database_pg import get_session

        lid = _uuid(link_id)
        if lid is None:
            return None
        where = [CaregiverLink.id == lid, CaregiverLink.revoked_at.is_(None)]
        if patient_id is not None:
            where.append(CaregiverLink.patient_id == uuid.UUID(patient_id))
        if caregiver is not None:
            where += [CaregiverLink.caregiver_username == caregiver, CaregiverLink.accepted_at.is_not(None)]
        async with get_session() as session:
            result = await session.execute(update(CaregiverLink).where(*where)
                                           .values(revoked_at=at, revoked_by_role=by_role)
                                           .returning(CaregiverLink))
            row = result.scalar_one_or_none()
            return _record(row) if row else None

    async def ensure_demo_link(self, caregiver: str, patient_username: str, now: datetime) -> None:
        """The demo caregiver's consent record for its demo patient, written once. A link that was later revoked
        stays revoked: nothing is written when any link for the demo caregiver exists."""
        from app.data.database_pg import get_session

        async with get_session() as session:
            if (await session.execute(select(CaregiverLink.id).where(
                    CaregiverLink.caregiver_username == caregiver).limit(1))).first() is not None:
                return
            pid = (await session.execute(select(PatientAccount.patient_id)
                                         .where(PatientAccount.username == patient_username))).scalar()
            if pid is None:
                return
            session.add(CaregiverLink(
                patient_id=pid, email=f"{caregiver}@example.test", token_sha256=hash_token(secrets.token_urlsafe(32)),
                invited_by=patient_username, created_at=now, expires_at=now, accepted_at=now,
                caregiver_username=caregiver))
        logger.info("caregiver.demo_link created")


# --- what a caregiver may read: reminders, adherence rates and upcoming visits (nothing else) ---

REMINDERS_SQL = text("""
    SELECT medication_name, reminder_time_1, reminder_time_2 FROM medications
    WHERE patient_id = CAST(:pid AS uuid) AND active = true
""")

# Taken share over the last 7, 30 and 90 days, anchored on the patient's latest answer (as the model features are),
# so a synthetic history ending in the past still has rates. Rates only: no dose times, answers or reasons.
ADHERENCE_SQL = text("""
    WITH anchor AS (SELECT MAX(event_date) AS d FROM adherence_events WHERE patient_id = CAST(:pid AS uuid))
    SELECT a.medication_name, a.event_date, a.taken, anchor.d AS as_of
    FROM adherence_events a, anchor
    WHERE a.patient_id = CAST(:pid AS uuid) AND a.event_date > anchor.d - 90
""")


def _rate(rows: list, since: date) -> float | None:
    window = [taken for event_date, taken in rows if event_date > since]
    return round(100.0 * sum(1 for t in window if t) / len(window), 1) if window else None


async def caregiver_summary(patient_id: str) -> dict:
    from app.data.database_pg import get_session, get_upcoming_visits

    async with get_session() as session:
        meds = (await session.execute(REMINDERS_SQL, {"pid": patient_id})).all()
        events = (await session.execute(ADHERENCE_SQL, {"pid": patient_id})).all()
    reminders = sorted(({"medication_name": m.medication_name, "time": t}
                        for m in meds for t in (m.reminder_time_1, m.reminder_time_2) if t),
                       key=lambda r: (r["time"], r["medication_name"]))
    as_of = events[0].as_of if events else None
    adherence = {"as_of": str(as_of) if as_of else None, "rate_7d": None, "rate_30d": None, "rate_90d": None,
                 "by_medication": []}
    if as_of:
        pairs = [(e.event_date, e.taken) for e in events]
        for days in (7, 30, 90):
            adherence[f"rate_{days}d"] = _rate(pairs, as_of - timedelta(days=days))
        # per medication only for the active ones (the reminders above): a stopped medicine's name is history the
        # caregiver was not given
        for name in sorted({e.medication_name for e in events} & {m.medication_name for m in meds}):
            mine = [(e.event_date, e.taken) for e in events if e.medication_name == name]
            adherence["by_medication"].append({"medication_name": name,
                                               "rate_30d": _rate(mine, as_of - timedelta(days=30))})
    today = str(date.today())
    # the status filter runs on up to 200 rows, so pending rows cannot push approved ones out of the usual 20; a visit
    # whose booked date (or, unbooked, whose window) is over is not upcoming
    visits = [{k: v[k] for k in ("visit_type", "window_start", "window_end", "visit_date", "status")}
              for v in await get_upcoming_visits(patient_id, limit=200)
              if v.get("status") in CAREGIVER_VISIT_STATUSES and (v.get("visit_date") or v.get("window_end") or today) >= today]
    return {"reminders": reminders, "adherence": adherence, "upcoming_visits": visits}


# A pending recommendation is a model suggestion no clinician has approved yet, so the caregiver never sees it
CAREGIVER_VISIT_STATUSES = ("approved", "modified", "self_reported")


def lookup_caregiver_login(username: str) -> dict | None:
    """Sync lookup for auth.authenticate: the caregiver account behind an email, or None.

    Only names with an @ reach the database. Any database error is logged and treated as no account.
    """
    address = (username or "").strip().lower()
    if "@" not in address or len(address) > 254:
        return None
    try:
        from app.data.database_pg import get_sync_session_factory

        with get_sync_session_factory()() as session:
            row = session.execute(select(CaregiverAccount.password_hash, CaregiverAccount.token_version)
                                  .where(CaregiverAccount.username == address)).first()
    except Exception as exc:  # a login must fail closed, never 500
        logger.warning("caregiver login lookup failed error=%s", type(exc).__name__)
        return None
    if row is None:
        return None
    return {"username": address, "password_hash": row[0], "name": "Caregiver", "token_version": row[1] or 0}


class SqlCaregiverCredentials:
    """Password reset (app.services.password_reset.CredentialStore) for caregiver_accounts only.

    The same flow, answers and limits as a patient reset. Demo logins (app.services.auth.USERS, caregiver1) are never
    found, and no query reads or writes staff_accounts or patient_accounts.
    """

    async def find_reset_account(self, email: str) -> str | None:
        from app.data.database_pg import get_session
        from app.services.auth import USERS

        address = (email or "").strip().lower()
        if "@" not in address or len(address) > 254 or address in {u.lower() for u in USERS}:
            return None
        async with get_session() as session:
            return (await session.execute(select(CaregiverAccount.username)
                                          .where(CaregiverAccount.username == address))).scalar()

    async def update_password_hash(self, username: str, password_hash: str) -> bool:
        from app.data.database_pg import get_session
        from app.services.auth import USERS

        if (username or "").lower() in {u.lower() for u in USERS}:
            return False
        async with get_session() as session:
            # a new token version: every caregiver session issued before the reset is refused from now on
            res = await session.execute(update(CaregiverAccount).where(CaregiverAccount.username == username)
                                        .values(password_hash=password_hash,
                                                token_version=CaregiverAccount.token_version + 1))
            return (res.rowcount or 0) > 0
