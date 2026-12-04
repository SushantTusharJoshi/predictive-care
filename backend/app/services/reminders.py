"""Medication Reminder Dispatch Service (FR-3.2.1).
Tiered reminders: 15-min warning → 5-min warning → dose due → 10-min missed alert.

In production, this runs on a scheduler (Celery Beat / APScheduler) and dispatches
via Twilio (SMS) + FCM/APNs (push). For the demo, it computes the schedule and
logs dispatches to the reminder_logs table.
"""
import logging
import uuid
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import text

from app.config import get_settings
from app.data.database_pg import get_session
from app.data.models_adherence import SNOOZE_MINUTES, UNVERIFIED_FLAG, DoseSnooze, DoseVerification
from app.data.models_pg import AdherenceEvent, ReminderLog
from app.services.notifications import notify_timezone

logger = logging.getLogger(__name__)


async def get_patient_reminder_schedule(patient_id: str) -> list[dict]:
    """Build the full reminder schedule for today for a patient.
    Returns a list of pending reminders with exact dispatch times.
    """
    async with get_session() as session:
        meds = await session.execute(
            text("""
                SELECT medication_id, medication_name, dosage, frequency,
                       reminder_time_1, reminder_time_2
                FROM medications
                WHERE patient_id = CAST(:pid AS uuid) AND active = true
            """),
            {"pid": patient_id}
        )
        schedule = []
        for med in meds:
            for reminder_time in [med.reminder_time_1, med.reminder_time_2]:
                if not reminder_time:
                    continue
                h, m = map(int, reminder_time.split(":"))
                dose_time = time(h, m)

                # Compute tiered reminder times
                w15 = _offset_time(dose_time, -15)
                w5 = _offset_time(dose_time, -5)
                missed = _offset_time(dose_time, 10)

                # Check if already responded today
                response = await session.execute(
                    text("""
                        SELECT taken, patient_response, taken_time
                        FROM adherence_events
                        WHERE patient_id = CAST(:pid AS uuid)
                        AND medication_name = :med
                        AND event_date = CURRENT_DATE
                        LIMIT 1
                    """),
                    {"pid": patient_id, "med": med.medication_name}
                )
                today_event = response.first()

                # Check trust score
                trust = await session.execute(
                    text("""
                        SELECT score, classification
                        FROM trust_scores
                        WHERE patient_id = CAST(:pid AS uuid) AND medication_name = :med
                        ORDER BY computed_at DESC LIMIT 1
                    """),
                    {"pid": patient_id, "med": med.medication_name}
                )
                trust_row = trust.first()

                # FR-3.2.2: a snooze today (no answer yet) schedules a re-reminder SNOOZE_MINUTES later
                snooze = None
                if not today_event:
                    snooze = (await session.execute(
                        text("""
                            SELECT remind_at FROM dose_snoozes
                            WHERE patient_id = CAST(:pid AS uuid) AND medication_name = :med
                            AND snoozed_at >= :since
                            ORDER BY remind_at DESC LIMIT 1
                        """),
                        {"pid": patient_id, "med": med.medication_name, "since": _local_midnight_utc()}
                    )).first()

                status = "snoozed" if snooze else "pending"
                if today_event:
                    if today_event.taken:
                        status = "taken"
                    elif today_event.patient_response == "YES":
                        # FR-3.2.4: a low-trust Yes waits for a clinician; it is not taken yet
                        status = "reported_unverified"
                    elif today_event.patient_response == "SNOOZE":
                        status = "snoozed"
                    elif today_event.patient_response in ("NO", "NO_RESPONSE"):
                        status = "missed"

                schedule.append({
                    "medication_id": str(med.medication_id),
                    "medication_name": med.medication_name,
                    "dosage": med.dosage,
                    "frequency": med.frequency,
                    "dose_time": reminder_time,
                    "status": status,
                    "trust_score": round(trust_row.score, 2) if trust_row else None,
                    "trust_classification": trust_row.classification if trust_row else None,
                    "reminders": [
                        {"type": "warning_15min", "time": _fmt(w15), "channel": "push"},
                        {"type": "warning_5min", "time": _fmt(w5), "channel": "push"},
                        {"type": "dose_due", "time": reminder_time, "channel": "push+sms"},
                        {"type": "missed_10min", "time": _fmt(missed), "channel": "sms+care_team",
                         "condition": "Only if no response to dose_due"},
                    ] + ([{"type": "snooze_10min", "time": _local_hhmm(snooze.remind_at), "channel": "push",
                           "condition": "Re-reminder after Snooze"}] if snooze else []),
                    "today_response": {
                        "taken": today_event.taken if today_event else None,
                        "response": today_event.patient_response if today_event else None,
                        "taken_time": today_event.taken_time if today_event else None,
                    } if today_event else None,
                })
        return schedule


async def dispatch_reminder(patient_id: str, medication_name: str,
                             reminder_type: str, channel: str = "push") -> dict:
    """Log a reminder dispatch. In production, this calls Twilio/FCM."""
    async with get_session() as session:
        log = ReminderLog(
            patient_id=patient_id,
            medication_name=medication_name,
            reminder_type=reminder_type,
            channel=channel,
        )
        session.add(log)

    logger.info(f"Reminder dispatched: {patient_id} / {medication_name} / {reminder_type} via {channel}")
    return {"status": "dispatched", "type": reminder_type, "channel": channel}


async def record_patient_response(patient_id: str, medication_name: str,
                                    response: str, taken_time: str = None, reason: str | None = None) -> dict:
    """Record a patient's response to a medication reminder.
    response: YES / NO / SNOOZE / NO_RESPONSE; reason: the optional free text for a NO (FR-3.2.2)

    SNOOZE is not a dose answer: it stores a dose_snoozes row with the re-reminder SNOOZE_MINUTES later and no
    adherence_events row, so it is never counted as a missed dose.

    FR-3.2.4: a "Yes" from a patient whose trust score is below TRUST_UNVERIFIED_THRESHOLD (default 0.6) is
    stored as reported but not taken (taken = false, patient_response = YES) with a pending dose_verifications
    row carrying the flag, until a clinician confirms or rejects it (app/routers/dose_verifications.py).
    """
    if response == "SNOOZE":
        return await _snooze(patient_id, medication_name)
    settings = get_settings()
    threshold = settings.trust_unverified_threshold
    async with get_session() as session:
        # Get current trust score
        trust = await session.execute(
            text("""
                SELECT score FROM trust_scores
                WHERE patient_id = CAST(:pid AS uuid) AND medication_name = :med
                ORDER BY computed_at DESC LIMIT 1
            """),
            {"pid": patient_id, "med": medication_name}
        )
        trust_row = trust.first()
        trust_score = trust_row.score if trust_row else 0.5

        reported_yes = response == "YES"
        unverified = reported_yes and trust_score < threshold
        taken = reported_yes and not unverified
        confidence = trust_score if reported_yes else None

        # FR-3.2.4: Low trust + YES = Unverified, not taken
        verified = False
        flag = UNVERIFIED_FLAG if unverified else None
        # A high-trust Yes is marked verified at once, unless TRUST_YES_REQUIRES_BACKING is on: then the trust score
        # alone never marks it; only a clinician's decision sets clinician_verified (the trust score's rates count a
        # Yes as taken only with a refill, a pill-box record or that confirmation)
        if taken and trust_score >= 0.85 and not settings.trust_yes_requires_backing:
            verified = True

        event_id = uuid.uuid4()
        event = AdherenceEvent(
            event_id=event_id,
            patient_id=patient_id,
            medication_name=medication_name,
            event_date=date.today(),
            taken=taken,
            taken_time=taken_time or datetime.now().strftime("%H:%M"),
            patient_response=response,
            system_confidence=round(confidence, 3) if confidence else None,
            clinician_verified=verified,
            reminder_15min_sent=True,
            reminder_5min_sent=True,
            missed_alert_sent=not reported_yes,
            source="app_confirm",
            reason_if_no=(reason or None) if response == "NO" else None,
        )
        session.add(event)
        review = None
        if unverified:
            await session.flush()  # the adherence row first: the review references it
            review = DoseVerification(event_id=event_id, patient_id=patient_id, medication_name=medication_name,
                                      event_date=event.event_date, flag=UNVERIFIED_FLAG,
                                      trust_score=round(trust_score, 3), trust_threshold=threshold)
            session.add(review)

        # Acknowledge the reminder
        await session.execute(
            text("""
                UPDATE reminder_logs SET acknowledged = true, acknowledged_at = NOW()
                WHERE patient_id = CAST(:pid AS uuid) AND medication_name = :med
                AND DATE(sent_at) = CURRENT_DATE AND acknowledged = false
            """),
            {"pid": patient_id, "med": medication_name}
        )
        if review is not None:
            await session.flush()
            review_id = review.id

    result = {
        "status": "recorded",
        "taken": taken,
        "response": response,
        "trust_score": round(trust_score, 3),
        "clinician_verified": verified,
    }
    if flag:
        result["flag"] = flag
        result["verification"] = "unverified"
        result["verification_id"] = review_id
        result["note"] = "Patient-Reported: Yes | System Confidence: Low. Requires clinician review or corroboration."
    return result


async def _snooze(patient_id: str, medication_name: str) -> dict:
    now = datetime.now(UTC).replace(tzinfo=None)
    remind_at = now + timedelta(minutes=SNOOZE_MINUTES)
    async with get_session() as session:
        session.add(DoseSnooze(patient_id=patient_id, medication_name=medication_name, snoozed_at=now,
                               remind_at=remind_at))
        # the reminder was answered (with a snooze); the re-reminder is the next one
        await session.execute(
            text("""
                UPDATE reminder_logs SET acknowledged = true, acknowledged_at = NOW()
                WHERE patient_id = CAST(:pid AS uuid) AND medication_name = :med
                AND DATE(sent_at) = CURRENT_DATE AND acknowledged = false
            """),
            {"pid": patient_id, "med": medication_name}
        )
    return {"status": "snoozed", "taken": False, "response": "SNOOZE",
            "remind_at": remind_at.replace(tzinfo=UTC).isoformat(), "remind_at_time": _local_hhmm(remind_at),
            "remind_in_minutes": SNOOZE_MINUTES}


async def check_missed_doses(patient_id: str) -> dict:
    """FR-3.3.4: Check for consecutive missed doses triggering care team alerts."""
    async with get_session() as session:
        result = await session.execute(
            text("""
                WITH recent AS (
                    SELECT medication_name, event_date, taken,
                           ROW_NUMBER() OVER (PARTITION BY medication_name ORDER BY event_date DESC) as rn
                    FROM adherence_events
                    WHERE patient_id = CAST(:pid AS uuid) AND event_date >= CURRENT_DATE - 7
                )
                SELECT medication_name,
                       COUNT(*) FILTER (WHERE NOT taken AND rn <= 3) as consecutive_misses
                FROM recent
                WHERE rn <= 3
                GROUP BY medication_name
                HAVING COUNT(*) FILTER (WHERE NOT taken AND rn <= 3) >= 3
            """),
            {"pid": patient_id}
        )
        critical_meds = [{"medication": r.medication_name, "consecutive_misses": r.consecutive_misses}
                         for r in result]

    if critical_meds:
        return {
            "alert_level": "critical",
            "message": "3+ consecutive missed doses detected. Direct outreach workflow triggered.",
            "medications": critical_meds,
        }
    return {"alert_level": "none", "medications": []}


def _offset_time(t: time, minutes: int) -> time:
    dt = datetime.combine(date.today(), t) + timedelta(minutes=minutes)
    return dt.time()


def _fmt(t: time) -> str:
    return t.strftime("%H:%M")


def _local_midnight_utc() -> datetime:
    """Today's midnight in NOTIFY_TIMEZONE as a naive UTC datetime (dose_snoozes stores naive UTC)."""
    tz = notify_timezone()
    midnight = datetime.combine(datetime.now(tz).date(), time(0), tzinfo=tz)
    return midnight.astimezone(UTC).replace(tzinfo=None)


def _local_hhmm(naive_utc: datetime) -> str:
    """A naive UTC datetime as HH:MM in NOTIFY_TIMEZONE, the clock the dose times are read in (FR-3.2.2).
    The server's own zone (UTC on the host) is never used, so a snooze shows next to its dose time."""
    return naive_utc.replace(tzinfo=UTC).astimezone(notify_timezone()).strftime("%H:%M")
