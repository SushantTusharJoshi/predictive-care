"""Postgres implementations for password reset and patient notifications.

    SqlResetStore              password_resets
    SqlNotificationSource      reads scheduling_recommendations, scheduled_visits, medications,
                               dose_snoozes and patient_accounts (read-only)
    SqlNotificationLog         notification_log (INSERT ... ON CONFLICT DO NOTHING claims a send)
    SqlPreferenceStore         notification_preferences

The credential write for password reset is not here: it belongs to the account store that owns the
password hashes (see app.services.password_reset.CredentialStore).
"""
from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.data.database_pg import get_session
from app.data.models_notifications import NotificationLog, NotificationPreference, PasswordReset
from app.services.notifications import AppointmentDue, DoseSchedule, Preferences, SnoozedDose
from app.services.password_reset import ResetRecord


def _reset(row: PasswordReset) -> ResetRecord:
    return ResetRecord(id=str(row.id), username=row.username, email_ref=row.email_ref,
                       token_sha256=row.token_sha256, created_at=row.created_at,
                       expires_at=row.expires_at, used_at=row.used_at)


class SqlResetStore:
    async def add(self, record: ResetRecord) -> None:
        async with get_session() as session:
            session.add(PasswordReset(id=uuid.UUID(record.id), username=record.username, email_ref=record.email_ref,
                                      token_sha256=record.token_sha256, created_at=record.created_at,
                                      expires_at=record.expires_at, used_at=record.used_at))

    async def get_by_hash(self, token_sha256: str) -> ResetRecord | None:
        async with get_session() as session:
            row = (await session.execute(
                select(PasswordReset).where(PasswordReset.token_sha256 == token_sha256))).scalar_one_or_none()
            return _reset(row) if row else None

    async def mark_used(self, record_id: str, at: datetime) -> bool:
        async with get_session() as session:
            result = await session.execute(
                update(PasswordReset)
                .where(PasswordReset.id == uuid.UUID(record_id), PasswordReset.used_at.is_(None))
                .values(used_at=at))
            return result.rowcount == 1

    async def close_open(self, username: str, at: datetime) -> int:
        async with get_session() as session:
            result = await session.execute(
                update(PasswordReset)
                .where(PasswordReset.username == username, PasswordReset.used_at.is_(None))
                .values(used_at=at))
            return result.rowcount or 0

    async def count_since(self, email_ref: str, since: datetime) -> int:
        async with get_session() as session:
            return (await session.execute(
                select(func.count(PasswordReset.id))
                .where(PasswordReset.email_ref == email_ref, PasswordReset.created_at > since))).scalar() or 0


# The coordinator's booked date (scheduled_visits, PC #47) when there is one; recommended_window_start otherwise.
_APPOINTMENTS = text("""
SELECT r.recommendation_id, r.patient_id, r.recommended_visit_type AS visit_type,
       r.recommended_window_start AS window_start, r.recommended_window_end AS window_end,
       COALESCE(v.visit_date, r.recommended_window_start) AS visit_date, a.email
FROM scheduling_recommendations r
JOIN patient_accounts a ON a.patient_id = r.patient_id
LEFT JOIN scheduled_visits v ON v.recommendation_id = r.recommendation_id
WHERE r.status = 'approved' AND a.email IS NOT NULL AND a.email_verified_at IS NOT NULL
  AND COALESCE(v.visit_date, r.recommended_window_start) BETWEEN :start AND :end
ORDER BY visit_date, r.recommendation_id
""")

_DOSES_SQL = """
SELECT m.medication_id, m.patient_id, m.medication_name, m.dosage, m.reminder_time_1, m.reminder_time_2, a.email{answers}
FROM medications m
JOIN patient_accounts a ON a.patient_id = m.patient_id
WHERE m.active IS TRUE AND a.email IS NOT NULL AND a.email_verified_at IS NOT NULL
  AND (m.reminder_time_1 IS NOT NULL OR m.reminder_time_2 IS NOT NULL)
ORDER BY m.medication_id
"""
_DOSES = text(_DOSES_SQL.format(answers=""))
# answered_days (FR-3.2.1 tiers, read only when they are on): the recent days with a Yes or No (or a recorded taken
# dose) for this medication, as stored (event_date is the server's date when the answer was recorded)
_DOSES_WITH_ANSWERS = text(_DOSES_SQL.format(answers=""",
       ARRAY(SELECT DISTINCT e.event_date FROM adherence_events e
             WHERE e.patient_id = m.patient_id AND e.medication_name = m.medication_name
               AND e.event_date >= CURRENT_DATE - 3
               AND (e.patient_response IN ('YES', 'NO') OR e.taken IS TRUE)) AS answered_days"""))


# Only for a medication still active, and only while the dose has no answer yet: a Yes or No for that medication on
# the snooze's day (adherence_events) ends the snooze, so no re-reminder follows it.
_SNOOZES = text("""
SELECT s.id, s.patient_id, s.medication_name, s.remind_at, a.email,
       (SELECT m.dosage FROM medications m WHERE m.patient_id = s.patient_id
        AND m.medication_name = s.medication_name AND m.active IS TRUE LIMIT 1) AS dosage
FROM dose_snoozes s
JOIN patient_accounts a ON a.patient_id = s.patient_id
WHERE a.email IS NOT NULL AND a.email_verified_at IS NOT NULL AND s.remind_at >= :since
  AND EXISTS (SELECT 1 FROM medications m WHERE m.patient_id = s.patient_id
              AND m.medication_name = s.medication_name AND m.active IS TRUE)
  AND NOT EXISTS (SELECT 1 FROM adherence_events e WHERE e.patient_id = s.patient_id
                  AND e.medication_name = s.medication_name AND e.event_date = CAST(s.snoozed_at AS date))
ORDER BY s.remind_at, s.id
""")


class SqlNotificationSource:
    async def approved_appointments(self, start: date, end: date) -> list[AppointmentDue]:
        async with get_session() as session:
            rows = (await session.execute(_APPOINTMENTS, {"start": start, "end": end})).all()
        return [AppointmentDue(recommendation_id=str(r.recommendation_id), patient_id=str(r.patient_id),
                               email=r.email, visit_type=r.visit_type, visit_date=r.visit_date,
                               window_start=r.window_start, window_end=r.window_end) for r in rows]

    async def dose_schedules(self, with_answers: bool = False) -> list[DoseSchedule]:
        async with get_session() as session:
            rows = (await session.execute(_DOSES_WITH_ANSWERS if with_answers else _DOSES)).all()
        return [DoseSchedule(medication_id=str(r.medication_id), patient_id=str(r.patient_id), email=r.email,
                             medication_name=r.medication_name, dosage=r.dosage,
                             reminder_time_1=r.reminder_time_1, reminder_time_2=r.reminder_time_2,
                             answered_days=frozenset(getattr(r, "answered_days", None) or ())) for r in rows]


    async def snoozed_doses(self, since: datetime) -> list[SnoozedDose]:
        naive = since.astimezone(UTC).replace(tzinfo=None)   # dose_snoozes stores naive UTC
        async with get_session() as session:
            rows = (await session.execute(_SNOOZES, {"since": naive})).all()
        return [SnoozedDose(snooze_id=r.id, patient_id=str(r.patient_id), email=r.email,
                            medication_name=r.medication_name, dosage=r.dosage,
                            remind_at=r.remind_at.replace(tzinfo=UTC)) for r in rows]


class SqlNotificationLog:
    async def claim(self, kind: str, patient_id: str, ref_id: str, window_key: str, at: datetime) -> int | None:
        async with get_session() as session:
            result = await session.execute(
                pg_insert(NotificationLog)
                .values(kind=kind, patient_id=uuid.UUID(patient_id), ref_id=ref_id, window_key=window_key, sent_at=at)
                .on_conflict_do_nothing(constraint="uq_notification_log_kind_ref_window")
                .returning(NotificationLog.id))
            return result.scalar()

    async def record_sent(self, log_id: int, provider_message_id: str | None) -> None:
        async with get_session() as session:
            await session.execute(update(NotificationLog).where(NotificationLog.id == log_id)
                                  .values(provider_message_id=provider_message_id[:255] if provider_message_id else None))

    async def release(self, log_id: int) -> None:
        async with get_session() as session:
            await session.execute(delete(NotificationLog).where(NotificationLog.id == log_id))

    async def count_since(self, since: datetime) -> int:
        async with get_session() as session:
            return (await session.execute(
                select(func.count(NotificationLog.id)).where(NotificationLog.sent_at >= since))).scalar() or 0


def _prefs(row: NotificationPreference | None) -> Preferences:
    if row is None:
        return Preferences()
    return Preferences(appointment_emails=bool(row.appointment_emails), dose_emails=bool(row.dose_emails))


class SqlPreferenceStore:
    async def get(self, patient_id: str) -> Preferences:
        async with get_session() as session:
            row = (await session.execute(select(NotificationPreference)
                                         .where(NotificationPreference.patient_id == uuid.UUID(patient_id)))).scalar()
            return _prefs(row)

    async def get_many(self, patient_ids: set[str]) -> dict[str, Preferences]:
        if not patient_ids:
            return {}
        async with get_session() as session:
            rows = (await session.execute(select(NotificationPreference).where(
                NotificationPreference.patient_id.in_([uuid.UUID(p) for p in patient_ids])))).scalars().all()
        found = {str(r.patient_id): _prefs(r) for r in rows}
        return {p: found.get(p, Preferences()) for p in patient_ids}

    async def update(self, patient_id: str, appointment_emails: bool | None = None,
                     dose_emails: bool | None = None) -> Preferences:
        changes = {k: v for k, v in (("appointment_emails", appointment_emails), ("dose_emails", dose_emails))
                   if v is not None}
        defaults = Preferences()
        values = {"patient_id": uuid.UUID(patient_id), "appointment_emails": defaults.appointment_emails,
                  "dose_emails": defaults.dose_emails, **changes}
        async with get_session() as session:
            stmt = pg_insert(NotificationPreference).values(**values)
            stmt = stmt.on_conflict_do_update(index_elements=[NotificationPreference.patient_id],
                                              set_={**changes, "updated_at": func.now()} if changes
                                              else {"updated_at": func.now()})
            await session.execute(stmt)
        return await self.get(patient_id)
