"""patient_accounts for email sign-up: the PatientAccounts implementation and the patient login lookup.

Credential model (sign-up accounts):
    username        the verified email, lowercased (the same value as patient_accounts.email)
    password_hash   bcrypt (passlib, the same CryptContext as AUTH_USERS), set on /onboarding/complete
    role            always "patient"; the account maps to the one patient_id it claimed
Demo patient logins (patient1..3) stay in the in-memory user table with password = username; their
patient_accounts rows have no password_hash, so this lookup never authenticates them.

ensure_schema() runs at startup and is idempotent: it adds password_hash, token_version and a unique index on
patient_id to a patient_accounts table that was created before them (and token_version to staff_accounts),
patients.source (default 'synthetic') and patients.phone to an older patients table, and the trigger that keeps
one login name from being both a staff and a patient account (ensure_login_name_guard).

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
    # a password reset increments it; tokens with an older version are refused (app.services.auth)
    "ALTER TABLE patient_accounts ADD COLUMN IF NOT EXISTS token_version INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE IF EXISTS staff_accounts ADD COLUMN IF NOT EXISTS token_version INTEGER NOT NULL DEFAULT 0",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_patient_accounts_patient_id ON patient_accounts (patient_id)",
    # reset rows hold a qualified account id ("staff:" or "patient:" plus a username of up to 254)
    "ALTER TABLE IF EXISTS password_resets ALTER COLUMN username TYPE VARCHAR(300)",
)


def ensure_schema(conn) -> None:
    """Sync connection (run_sync). Safe to run on every start."""
    for statement in SCHEMA_SQL:
        conn.execute(text(statement))
    ensure_login_name_guard(conn)


# One login name is a staff account or a patient account, never both. Each table is unique on its own; this trigger
# covers the pair. It takes a transaction-scoped advisory lock on the lowercased name, so a second insert of the same
# name into either table waits for the first to commit or roll back, then sees its row and fails with a unique
# violation, which the stores already map to AccountExists and EmailAlreadyLinked. The two-key lock form is a key
# space of its own, apart from the one-key lock in app.data.assign_mrn.
LOGIN_NAME_LOCK_CLASS = 2026112901
LOGIN_NAME_FUNCTION = f"""
CREATE OR REPLACE FUNCTION pc_one_login_name() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    names text[] := ARRAY[lower(NEW.username)];
    n text;
BEGIN
    IF TG_TABLE_NAME = 'patient_accounts' THEN
        IF NEW.email IS NOT NULL THEN
            names := names || lower(NEW.email);
        END IF;
    END IF;
    names := ARRAY(SELECT DISTINCT x FROM unnest(names) AS x ORDER BY x);
    FOREACH n IN ARRAY names LOOP
        PERFORM pg_advisory_xact_lock({LOGIN_NAME_LOCK_CLASS}, hashtext(n));
    END LOOP;
    IF TG_TABLE_NAME = 'staff_accounts' THEN
        IF EXISTS (SELECT 1 FROM patient_accounts WHERE username = ANY(names) OR email = ANY(names)) THEN
            RAISE EXCEPTION 'login name is already a patient account' USING ERRCODE = 'unique_violation';
        END IF;
    ELSIF EXISTS (SELECT 1 FROM staff_accounts WHERE username = ANY(names)) THEN
        RAISE EXCEPTION 'login name is already a staff account' USING ERRCODE = 'unique_violation';
    END IF;
    RETURN NEW;
END
$$
"""
LOGIN_NAME_TABLES = ("staff_accounts", "patient_accounts")


def ensure_login_name_guard(conn) -> list[str]:
    """Sync connection (run_sync). The trigger on both tables, created only when both exist and only where it is
    missing. Returns the tables it added the trigger to."""
    present = [t for t in LOGIN_NAME_TABLES if conn.execute(text("SELECT to_regclass(:t)"), {"t": t}).scalar()]
    if len(present) != len(LOGIN_NAME_TABLES):
        return []
    # two API workers starting at once must not replace the function at the same moment
    conn.execute(text("SELECT pg_advisory_xact_lock(:c, 0)"), {"c": LOGIN_NAME_LOCK_CLASS})
    conn.execute(text(LOGIN_NAME_FUNCTION))
    added = []
    for table in LOGIN_NAME_TABLES:
        exists = conn.execute(text(
            "SELECT 1 FROM pg_trigger WHERE tgname = 'pc_one_login_name' AND tgrelid = to_regclass(:t)"),
            {"t": table}).first()
        if not exists:
            conn.execute(text(f"CREATE TRIGGER pc_one_login_name BEFORE INSERT ON {table} "
                              "FOR EACH ROW EXECUTE FUNCTION pc_one_login_name()"))
            added.append(table)
    return added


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
            # a caregiver login (FR-3.3.5) too: the login checks patient accounts first, so it would be shadowed
            from app.data.models_caregivers import CaregiverAccount
            carer = await session.execute(select(CaregiverAccount.username).where(CaregiverAccount.username == address))
            if carer.first() is not None:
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
            # a new token version: every token issued before the reset is refused from now on
            res = await session.execute(update(PatientAccount).where(
                PatientAccount.username == username, PatientAccount.password_hash.is_not(None)
            ).values(password_hash=password_hash, token_version=PatientAccount.token_version + 1))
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
            row = session.execute(select(PatientAccount.password_hash, PatientAccount.token_version).where(
                PatientAccount.username == address, PatientAccount.password_hash.is_not(None))).first()
    except Exception as exc:  # a login must fail closed, never 500
        logger.warning("patient login lookup failed error=%s", type(exc).__name__)
        return None
    if row is None:
        return None
    return {"username": address, "password_hash": row[0], "name": "Patient", "token_version": row[1] or 0}


def wire_onboarding() -> bool:
    """Startup: the onboarding service on Postgres and the sign-up login lookup.

    A bad email configuration leaves the routes at 503 and logs the variable names; the API still starts.
    """
    from app.routers.onboarding import build_default_service, set_onboarding_service
    from app.services.auth import set_account_lookup
    from app.services.email_sender import EmailConfigError

    set_account_lookup(lookup_login)
    from app.data.models_caregivers import SqlCaregiverCredentials
    from app.data.models_staff import SqlStaffCredentials
    from app.routers.password_reset import set_credential_store
    from app.services.password_reset import AccountCredentials

    set_credential_store(AccountCredentials(staff=SqlStaffCredentials(), patients=SqlPatientAccounts(),
                                            caregivers=SqlCaregiverCredentials()))
    try:
        set_onboarding_service(build_default_service(accounts=SqlPatientAccounts()))
    except EmailConfigError as exc:
        logger.error("Onboarding disabled: %s", exc)
        set_onboarding_service(None)
        return False
    return True
