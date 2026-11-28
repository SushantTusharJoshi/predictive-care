"""In-memory stand-ins for the onboarding interfaces. Tests only: the app uses the Postgres
store and the patient_accounts implementation from the roles work."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from app.services.email_sender import SendResult, VerificationEmail
from app.services.onboarding import (
    EmailAlreadyLinked,
    OnboardingService,
    PatientRef,
    VerificationRecord,
)

# Existing synthetic patients; sign-up never claims or copies them.
SYNTHETIC_PATIENTS = [
    PatientRef("00000000-0000-4000-8000-000000000003", "PC-0000003"),
    PatientRef("00000000-0000-4000-8000-000000000001", "PC-0000001"),
    PatientRef("00000000-0000-4000-8000-000000000002", "PC-0000002"),
]


class Clock:
    def __init__(self):
        self.now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw) -> None:
        self.now += timedelta(**kw)


class InMemoryVerificationStore:
    def __init__(self):
        self.rows: dict[str, VerificationRecord] = {}

    async def add(self, record: VerificationRecord) -> None:
        self.rows[record.id] = replace(record)

    async def get_by_hash(self, token_sha256: str) -> VerificationRecord | None:
        for row in self.rows.values():
            if row.token_sha256 == token_sha256:
                return replace(row)
        return None

    async def mark_used(self, record_id: str, at: datetime) -> bool:
        row = self.rows.get(record_id)
        if row is None or row.used_at is not None:
            return False
        row.used_at = at
        return True

    async def count_since(self, email: str, since: datetime) -> int:
        return sum(1 for r in self.rows.values() if r.email == email and r.created_at > since)


class InMemoryPatientAccounts:
    """Mirrors the sign-up write: patients (existing synthetic rows plus new 'signup' rows), care_team,
    signup_visits and patient_accounts (email unique and lowercased)."""

    def __init__(self, existing=None):
        from app.data.assign_mrn import format_mrn

        self.format_mrn = format_mrn
        self.patients: dict[str, dict] = {p.patient_id: {"mrn": p.mrn, "source": "synthetic", "first_name": "Synthetic",
                                                         "last_name": "Patient", "phone": "5550100"}
                                          for p in (existing if existing is not None else SYNTHETIC_PATIENTS)}
        self.care_team: list[tuple[str, str, str]] = []
        self.visits: list[dict] = []
        self.by_email: dict[str, str] = {}
        self.password_hash: dict[str, str | None] = {}

    async def is_email_linked(self, email: str) -> bool:
        return email.lower() in self.by_email

    async def create_signup_patient(self, email: str, profile) -> PatientRef:
        import uuid

        from app.data.assign_care_teams import team_for

        if email.lower() in self.by_email:
            raise EmailAlreadyLinked()
        pid = str(uuid.uuid4())
        mrn = self.format_mrn(max(int(p["mrn"][3:]) for p in self.patients.values()) + 1 if self.patients else 1)
        self.patients[pid] = {"mrn": mrn, "source": "signup", "first_name": profile.first_name or "",
                              "last_name": profile.last_name or "", "date_of_birth": profile.date_of_birth,
                              "phone": profile.phone}
        self.care_team += [(pid, u, r) for u, r in team_for(pid)]
        if profile.visit_type and profile.visit_date:
            self.visits.append({"patient_id": pid, "visit_type": profile.visit_type, "visit_date": profile.visit_date})
        self.by_email[email.lower()] = pid
        self.password_hash[email.lower()] = profile.password_hash
        return PatientRef(pid, mrn)

    # The same two reads the app makes from patient_accounts: the login lookup and the login's patient.
    def lookup_login(self, username: str) -> dict | None:
        address = username.strip().lower()
        if not self.password_hash.get(address):
            return None
        return {"username": address, "password_hash": self.password_hash[address], "name": "Patient"}

    async def account_patient_id(self, username: str) -> str | None:
        return self.by_email.get(username)


class RecordingSender:
    name = "recording"

    def __init__(self):
        self.sent: list[VerificationEmail] = []

    def send(self, message: VerificationEmail) -> SendResult:
        self.sent.append(message)
        return SendResult(provider=self.name, message_id=f"m{len(self.sent)}")


def make_service(sender=None, **kw) -> tuple[OnboardingService, dict]:
    parts = {
        "store": InMemoryVerificationStore(),
        "accounts": InMemoryPatientAccounts(),
        "sender": sender or RecordingSender(),
        "clock": Clock(),
    }
    parts.update(kw)
    service = OnboardingService(verify_url="http://localhost:3000/signup/verify", **parts)
    return service, parts


def token_from(message: VerificationEmail) -> str:
    return message.link.split("token=", 1)[1]
