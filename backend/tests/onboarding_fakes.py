"""In-memory stand-ins for the onboarding interfaces. Tests only: the app uses the Postgres
store and the patient_accounts implementation from the roles work."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from app.services.email_sender import SendResult, VerificationEmail
from app.services.onboarding import (
    EmailAlreadyLinked,
    OnboardingService,
    PatientAlreadyClaimed,
    PatientRef,
    VerificationRecord,
)

# Synthetic ids and MRNs, deliberately out of order to prove the pick sorts.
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


class InMemoryPatientDirectory:
    def __init__(self, patients=None):
        self._patients = list(patients if patients is not None else SYNTHETIC_PATIENTS)

    def snapshot(self) -> list[PatientRef]:
        return list(self._patients)

    async def patients(self, offset: int, limit: int) -> list[PatientRef]:
        ordered = sorted(self._patients, key=lambda p: p.patient_id)
        return ordered[offset:offset + limit]


class InMemoryPatientAccounts:
    """Mirrors patient_accounts: email unique and lowercased, one account per patient."""

    def __init__(self):
        self.by_email: dict[str, str] = {}
        self.password_hash: dict[str, str | None] = {}

    async def is_email_linked(self, email: str) -> bool:
        return email.lower() in self.by_email

    async def claimed_patient_ids(self) -> set[str]:
        return set(self.by_email.values())

    async def link_patient_account(self, email: str, patient_id: str, password_hash: str | None = None) -> None:
        if email.lower() in self.by_email:
            raise EmailAlreadyLinked()
        if patient_id in self.by_email.values():
            raise PatientAlreadyClaimed()
        self.by_email[email.lower()] = patient_id
        self.password_hash[email.lower()] = password_hash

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
        "patients": InMemoryPatientDirectory(),
        "accounts": InMemoryPatientAccounts(),
        "sender": sender or RecordingSender(),
        "clock": Clock(),
    }
    parts.update(kw)
    service = OnboardingService(verify_url="http://localhost:3000/signup/verify", **parts)
    return service, parts


def token_from(message: VerificationEmail) -> str:
    return message.link.split("token=", 1)[1]
