"""In-memory stand-ins for the password reset and notification interfaces. Tests only."""
from dataclasses import replace
from datetime import datetime

from app.services.notifications import AppointmentDue, DoseSchedule, Preferences
from app.services.password_reset import ResetRecord


class InMemoryCredentialStore:
    """The reference CredentialStore: verified email -> (username, bcrypt hash)."""

    def __init__(self, accounts: dict[str, str] | None = None):
        # email -> username; hashes by username
        self.by_email = dict(accounts or {})
        self.hashes: dict[str, str] = {u: "old-hash" for u in self.by_email.values()}

    async def find_reset_account(self, email: str) -> str | None:
        return self.by_email.get(email.lower())

    async def update_password_hash(self, username: str, password_hash: str) -> bool:
        if username not in self.hashes:
            return False
        self.hashes[username] = password_hash
        return True


class InMemoryResetStore:
    def __init__(self):
        self.rows: dict[str, ResetRecord] = {}

    async def add(self, record: ResetRecord) -> None:
        self.rows[record.id] = replace(record)

    async def get_by_hash(self, token_sha256: str) -> ResetRecord | None:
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

    async def close_open(self, username: str, at: datetime) -> int:
        n = 0
        for row in self.rows.values():
            if row.username == username and row.used_at is None:
                row.used_at, n = at, n + 1
        return n

    async def count_since(self, email_ref: str, since: datetime) -> int:
        return sum(1 for r in self.rows.values() if r.email_ref == email_ref and r.created_at > since)


class InMemorySource:
    def __init__(self, appointments: list[AppointmentDue] | None = None, doses: list[DoseSchedule] | None = None,
                 snoozes: list | None = None):
        self.appointments = list(appointments or [])
        self.doses = list(doses or [])
        self.snoozes = list(snoozes or [])

    async def approved_appointments(self, start, end) -> list[AppointmentDue]:
        return [a for a in self.appointments if start <= a.visit_date <= end]

    async def dose_schedules(self, with_answers: bool = False) -> list[DoseSchedule]:
        self.with_answers_calls = getattr(self, "with_answers_calls", []) + [with_answers]
        return list(self.doses)

    async def snoozed_doses(self, since) -> list:
        return [s for s in self.snoozes if s.remind_at >= since]


class InMemoryLog:
    """Mirrors notification_log: UNIQUE (kind, ref_id, window_key)."""

    def __init__(self):
        self.rows: dict[int, dict] = {}
        self._next = 1

    async def claim(self, kind, patient_id, ref_id, window_key, at) -> int | None:
        if any((r["kind"], r["ref_id"], r["window_key"]) == (kind, ref_id, window_key) for r in self.rows.values()):
            return None
        log_id, self._next = self._next, self._next + 1
        self.rows[log_id] = {"kind": kind, "patient_id": patient_id, "ref_id": ref_id, "window_key": window_key,
                             "sent_at": at, "provider_message_id": None}
        return log_id

    async def record_sent(self, log_id, provider_message_id) -> None:
        self.rows[log_id]["provider_message_id"] = provider_message_id

    async def release(self, log_id) -> None:
        self.rows.pop(log_id, None)

    async def count_since(self, since) -> int:
        return sum(1 for r in self.rows.values() if r["sent_at"] >= since)


class InMemoryPreferences:
    def __init__(self, initial: dict[str, Preferences] | None = None):
        self.rows = dict(initial or {})

    async def get(self, patient_id: str) -> Preferences:
        return self.rows.get(patient_id, Preferences())

    async def get_many(self, patient_ids: set[str]) -> dict[str, Preferences]:
        return {p: self.rows.get(p, Preferences()) for p in patient_ids}

    async def update(self, patient_id: str, appointment_emails=None, dose_emails=None) -> Preferences:
        current = self.rows.get(patient_id, Preferences())
        self.rows[patient_id] = Preferences(
            appointment_emails=current.appointment_emails if appointment_emails is None else appointment_emails,
            dose_emails=current.dose_emails if dose_emails is None else dose_emails)
        return self.rows[patient_id]
