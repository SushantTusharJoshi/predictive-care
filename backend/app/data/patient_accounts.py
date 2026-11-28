"""patient_accounts for email sign-up: the PatientAccounts implementation and the patient login lookup.

Credential model (sign-up accounts):
    username        the verified email, lowercased (the same value as patient_accounts.email)
    password_hash   bcrypt (passlib, the same CryptContext as AUTH_USERS), set on /onboarding/complete
    role            always "patient"; the account maps to the one patient_id it claimed
Demo patient logins (patient1..3) stay in the in-memory user table with password = username; their
patient_accounts rows have no password_hash, so this lookup never authenticates them.

ensure_schema() runs at startup and is idempotent: it adds password_hash and a unique index on
patient_id to a patient_accounts table that was created before either existed, and patients.source
(default 'synthetic') and patients.phone to an older patients table.

create_signup_patient() is the only writer of sign-up patients: one new patients row with source 'signup'
and only the entered fields, the next MRN, the seeded care team (assign_care_teams.team_for), the optional
signup_visits row and the account, all in one transaction. No clinical rows are created or copied.
"""
from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import null, or_, select, text
from sqlalchemy.exc import IntegrityError

import app.data.models_onboarding  # noqa: F401  registers email_verifications before init_db's create_all
from app.data.models_pg import PatientAccount
from app.services.onboarding import EmailAlreadyLinked, PatientAlreadyClaimed, PatientRef, SignupProfile

logger = logging.getLogger(__name__)

SCHEMA_SQL = (
    "ALTER TABLE patients ADD COLUMN IF NOT EXISTS source VARCHAR(20) NOT NULL DEFAULT 'synthetic'",
    "ALTER TABLE patients ADD COLUMN IF NOT EXISTS phone VARCHAR(20)",
    "ALTER TABLE patient_accounts ADD COLUMN IF NOT EXISTS password_hash VARCHAR(255)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_patient_accounts_patient_id ON patient_accounts (patient_id)",
    # reset rows hold a qualified account id ("staff:" or "patient:" plus a username of up to 254)
    "ALTER TABLE IF EXISTS password_resets ALTER COLUMN username TYPE VARCHAR(300)",
)


def ensure_schema(conn) -> None:
    """Sync connection (run_sync). Safe to run on every start."""
    for statement in SCHEMA_SQL:
        conn.execute(text(statement))


def _static_usernames() -> set[str]:
    from app.services.auth import USERS
    return {u.lower() for u in USERS}


class SqlPatientAccounts:
    """PatientAccounts on the real patient_accounts table."""

    async def is_email_linked(self, email: str) -> bool:
        from app.data.database_pg import get_session
        from app.data.models_staff import StaffAccount

        address = email.strip().lower()
        if address in _static_usernames():
            return True
        async with get_session() as session:
            # an invited staff login (staff_accounts) counts as taken: same generic answer, nothing sent
            staff = await session.execute(select(StaffAccount.username).where(StaffAccount.username == address))
            if staff.first() is not None:
                return True
            row = await session.execute(select(PatientAccount.username).where(
                or_(PatientAccount.email == address, PatientAccount.username == address)).limit(1))
            return row.first() is not None

    async def claimed_patient_ids(self) -> set[str]:
        from app.data.database_pg import get_session

        async with get_session() as session:
            return {str(p) for p in (await session.execute(select(PatientAccount.patient_id))).scalars()}

    async def link_patient_account(self, email: str, patient_id: str, password_hash: str | None = None) -> None:
        """Insert the account with email_verified_at = now. Unique violations map to the onboarding errors."""
        from app.data.database_pg import get_session

        address = email.strip().lower()
        if address in _static_usernames():
            raise EmailAlreadyLinked()
        row = PatientAccount(username=address, patient_id=uuid.UUID(str(patient_id)), email=address,
                             email_verified_at=datetime.now(UTC).replace(tzinfo=None),
                             password_hash=password_hash)
        try:
            async with get_session() as session:
                session.add(row)
                await session.flush()
        except IntegrityError:
            # Which unique key lost the race decides the error; checked after the rollback.
            if await self.is_email_linked(address):
                raise EmailAlreadyLinked() from None
            if str(patient_id) in await self.claimed_patient_ids():
                raise PatientAlreadyClaimed() from None
            raise

    async def create_signup_patient(self, email: str, profile: SignupProfile) -> PatientRef:
        """One transaction: patient (source 'signup'), care team, optional visit, account."""
        from app.data.assign_care_teams import team_for
        from app.data.assign_mrn import format_mrn
        from app.data.database_pg import get_session
        from app.data.models_onboarding import SignupVisit
        from app.data.models_pg import CareTeam, Patient
        from app.services.signup_profile import age_on

        address = email.strip().lower()
        # checked before nextval: a sequence value is never given back, so a duplicate would skip an MRN
        if await self.is_email_linked(address):
            raise EmailAlreadyLinked()
        pid = uuid.uuid4()
        now = datetime.now(UTC).replace(tzinfo=None)
        try:
            async with get_session() as session:
                # the sequence assign_mrns keeps in step with the highest MRN at startup
                mrn = format_mrn(int((await session.execute(text("SELECT nextval('patient_mrn_seq')"))).scalar()))
                dob = profile.date_of_birth
                session.add(Patient(patient_id=pid, mrn=mrn, source="signup",
                                    first_name=profile.first_name or "", last_name=profile.last_name or "",
                                    date_of_birth=dob, age=age_on(dob, now.date()) if dob else None,
                                    phone=profile.phone,
                                    # null(): a plain None lets the column defaults (False, 0) fill in
                                    smoker=null(), n_sdoh_risks=null(), sdoh_risk_factors=null()))
                await session.flush()
                for username, role in team_for(str(pid)):
                    session.add(CareTeam(patient_id=pid, staff_username=username, role=role))
                if profile.visit_type and profile.visit_date:
                    session.add(SignupVisit(patient_id=pid, visit_type=profile.visit_type,
                                            visit_date=profile.visit_date))
                session.add(PatientAccount(username=address, patient_id=pid, email=address, email_verified_at=now,
                                           password_hash=profile.password_hash))
                await session.flush()
        except IntegrityError:
            if await self.is_email_linked(address):
                raise EmailAlreadyLinked() from None
            raise
        return PatientRef(patient_id=str(pid), mrn=mrn)

    async def find_reset_account(self, email: str) -> str | None:
        """Password reset: the username of the verified sign-up account with this email and a password, or None."""
        from app.data.database_pg import get_session

        address = (email or "").strip().lower()
        if "@" not in address or address in _static_usernames():
            return None
        async with get_session() as session:
            row = await session.execute(select(PatientAccount.username).where(
                PatientAccount.email == address,
                PatientAccount.email_verified_at.is_not(None),
                PatientAccount.password_hash.is_not(None)).limit(1))
            hit = row.first()
            return hit[0] if hit else None

    async def update_password_hash(self, username: str, password_hash: str) -> bool:
        """Password reset: store a new bcrypt hash for a sign-up account. True when a row changed."""
        from sqlalchemy import update

        from app.data.database_pg import get_session

        async with get_session() as session:
            res = await session.execute(update(PatientAccount).where(
                PatientAccount.username == username, PatientAccount.password_hash.is_not(None)
            ).values(password_hash=password_hash))
            return (res.rowcount or 0) > 0


def lookup_login(username: str) -> dict | None:
    """Sync lookup for auth.authenticate: the sign-up account behind an email, or None.

    Only names with an @ reach the database. Any database error is logged and treated as no account.
    """
    address = (username or "").strip().lower()
    if "@" not in address or len(address) > 254:
        return None
    try:
        from app.data.database_pg import get_sync_session_factory

        with get_sync_session_factory()() as session:
            row = session.execute(select(PatientAccount.password_hash).where(
                PatientAccount.username == address, PatientAccount.password_hash.is_not(None))).first()
    except Exception as exc:  # a login must fail closed, never 500
        logger.warning("patient login lookup failed error=%s", type(exc).__name__)
        return None
    if row is None:
        return None
    return {"username": address, "password_hash": row[0], "name": "Patient"}


def wire_onboarding() -> bool:
    """Startup: the onboarding service on Postgres and the sign-up login lookup.

    A bad email configuration leaves the routes at 503 and logs the variable names; the API still starts.
    """
    from app.routers.onboarding import build_default_service, set_onboarding_service
    from app.services.auth import set_account_lookup
    from app.services.email_sender import EmailConfigError

    set_account_lookup(lookup_login)
    from app.data.models_staff import SqlStaffCredentials
    from app.routers.password_reset import set_credential_store
    from app.services.password_reset import AccountCredentials

    set_credential_store(AccountCredentials(staff=SqlStaffCredentials(), patients=SqlPatientAccounts()))
    try:
        set_onboarding_service(build_default_service(accounts=SqlPatientAccounts()))
    except EmailConfigError as exc:
        logger.error("Onboarding disabled: %s", exc)
        set_onboarding_service(None)
        return False
    return True
