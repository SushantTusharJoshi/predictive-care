"""Patient reminder emails: approved-visit reminders and dose reminders.

    send_due_notifications(now)   the job. Idempotent (each send is claimed in notification_log first,
                                  UNIQUE on kind + ref_id + window_key), capped per UTC day
                                  (NOTIFY_DAILY_CAP, default 250, under Brevo's free 300/day), and it never
                                  mails a reserved or demo domain (example.com, *.test, *.invalid, ...).

Appointment reminder: a scheduling_recommendations row with status approved, for a patient with a
verified email and appointment emails on. The visit date is the coordinator's scheduled date when that
column exists, else recommended_window_start; the visit is taken to start at APPOINTMENT_HOUR local time
(NOTIFY_TIMEZONE, default UTC) and the email goes out once, from 24 hours before until the visit starts.
Content: visit type and date window only, plus the synthetic-demo disclaimer.

Dose reminder: an active medication's reminder_time_1 / reminder_time_2 (HH:MM, local time) for a patient
with a verified email who opted in (dose emails are off by default). Sent once per dose per day, from the
dose time until DOSE_WINDOW later. Content: medication name and dose, and a link to the portal.
A dose the patient snoozed (dose_snoozes) gets the same email once more, from its re-reminder time (10 minutes
after the snooze) until DOSE_WINDOW later, so it goes out on the first run after that time.

FR-3.2.1 tiers (NOTIFY_DOSE_TIERS=true, off by default because a dose can then take up to four emails against the daily
cap): a reminder 15 minutes before the dose time (sent from T-15 until T-5), one 5 minutes before (from T-5 until T),
the dose-time email above, and a missed-dose email 10 minutes after (from T+10 until DOSE_WINDOW later) only while the
dose has no Yes or No for that day. A tier is sent once (its own claim) and only inside its own window, so a late run
skips a tier whose moment has passed instead of sending several at once. The before-dose tiers are skipped once the
dose is answered. True 15 and 5 minute timing needs a scheduler that runs every 5 minutes.

Every email carries a signed unsubscribe link. Log lines carry email_ref pseudonyms, never addresses or tokens.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Protocol
from urllib.parse import urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.services.email_sender import EmailSender, EmailSendError, VerificationEmail, email_ref

logger = logging.getLogger(__name__)

KIND_APPOINTMENT, KIND_DOSE = "appointment", "dose"
UNSUBSCRIBE_KINDS = (KIND_APPOINTMENT, KIND_DOSE, "all")
DEFAULT_DAILY_CAP = 250
APPOINTMENT_LEAD = timedelta(hours=24)
APPOINTMENT_HOUR = time(9, 0)
DOSE_WINDOW = timedelta(minutes=45)  # the cron runs every 15 minutes; GitHub may start it late
# FR-3.2.1 tiers: (name, start offset from the dose time, end offset); "missed" also needs the dose unanswered
DOSE_TIERS = (("w15", timedelta(minutes=-15), timedelta(minutes=-5)),
              ("w5", timedelta(minutes=-5), timedelta(0)),
              ("missed", timedelta(minutes=10), timedelta(minutes=10) + DOSE_WINDOW))
DEFAULT_APP_URL = "http://localhost:3000"
DISCLAIMER = ("PredictiveCare is a synthetic demo: this message is about demo data, not real medical care, "
              "and is not medical advice.")

# Reserved (RFC 2606 / RFC 6761) and demo domains: never sent to, so seeded accounts cannot mail anyone.
RESERVED_DOMAINS = frozenset({"example.com", "example.org", "example.net", "example.test"})
RESERVED_SUFFIXES = (".test", ".invalid", ".example", ".localhost", ".local")


def is_reserved_address(email: str) -> bool:
    domain = (email or "").rpartition("@")[2].strip().lower().rstrip(".")
    if not domain:
        return True
    return (domain in RESERVED_DOMAINS or domain in {s.lstrip(".") for s in RESERVED_SUFFIXES}
            or domain.endswith(RESERVED_SUFFIXES) or any(domain.endswith("." + d) for d in RESERVED_DOMAINS))


def daily_cap(env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    try:
        value = int(env.get("NOTIFY_DAILY_CAP") or DEFAULT_DAILY_CAP)
    except ValueError:
        return DEFAULT_DAILY_CAP
    return max(0, value)


def dose_tiers_enabled(env: Mapping[str, str] | None = None) -> bool:
    """NOTIFY_DOSE_TIERS=true turns on the 15 and 5 minute reminders and the missed-dose email (FR-3.2.1)."""
    env = os.environ if env is None else env
    return (env.get("NOTIFY_DOSE_TIERS") or "").strip().lower() in ("1", "true", "yes", "on")


def notify_timezone(env: Mapping[str, str] | None = None) -> ZoneInfo:
    env = os.environ if env is None else env
    try:
        return ZoneInfo((env.get("NOTIFY_TIMEZONE") or "UTC").strip())
    except (ZoneInfoNotFoundError, ValueError):
        logger.warning("NOTIFY_TIMEZONE is not a known zone; using UTC")
        return ZoneInfo("UTC")


# --- signed unsubscribe tokens ---

def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class UnsubscribeSigner:
    """HMAC-SHA256 over {patient_id, kind}. The key is derived from a secret, so it is not the JWT key itself."""

    def __init__(self, secret: str):
        if not secret:
            raise ValueError("an unsubscribe signing secret is required")
        self._key = hmac.new(secret.encode(), b"predictivecare-unsubscribe-v1", hashlib.sha256).digest()

    def sign(self, patient_id: str, kind: str) -> str:
        if kind not in UNSUBSCRIBE_KINDS:
            raise ValueError("unknown notification kind")
        body = _b64(json.dumps({"p": patient_id, "k": kind}, separators=(",", ":")).encode())
        mac = _b64(hmac.new(self._key, body.encode(), hashlib.sha256).digest())
        return f"{body}.{mac}"

    def verify(self, token: str) -> tuple[str, str] | None:
        """(patient_id, kind) for a genuine token, else None."""
        if not isinstance(token, str) or len(token) > 512 or token.count(".") != 1:
            return None
        body, mac = token.split(".")
        expected = _b64(hmac.new(self._key, body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(mac.encode(), expected.encode()):
            return None
        try:
            data = json.loads(_unb64(body))
        except (ValueError, UnicodeDecodeError):
            return None
        if not isinstance(data, dict) or data.get("k") not in UNSUBSCRIBE_KINDS or not isinstance(data.get("p"), str):
            return None
        return data["p"], data["k"]


# --- interfaces ---

@dataclass(frozen=True)
class AppointmentDue:
    recommendation_id: str
    patient_id: str
    email: str
    visit_type: str | None
    visit_date: date
    window_start: date | None
    window_end: date | None


@dataclass(frozen=True)
class DoseSchedule:
    medication_id: str
    patient_id: str
    email: str
    medication_name: str
    dosage: str | None
    reminder_time_1: str | None
    reminder_time_2: str | None
    answered_days: frozenset = frozenset()   # server dates with a Yes or No for this medication (FR-3.2.1 tiers)


@dataclass(frozen=True)
class SnoozedDose:
    """A "Snooze 10 min" (dose_snoozes, FR-3.2.2): the re-reminder is due at remind_at (aware UTC)."""
    snooze_id: int
    patient_id: str
    email: str
    medication_name: str
    dosage: str | None
    remind_at: datetime


@dataclass(frozen=True)
class Preferences:
    appointment_emails: bool = True
    dose_emails: bool = False


class NotificationSource(Protocol):
    async def approved_appointments(self, start: date, end: date) -> list[AppointmentDue]:
        """Approved visits whose visit date is in [start, end], for patients with a verified email."""
        ...

    async def dose_schedules(self, with_answers: bool = False) -> list[DoseSchedule]:
        """Active medications with a reminder time, for patients with a verified email; with_answers fills
        answered_days (the server dates with a Yes or No for that medication)."""
        ...

    async def snoozed_doses(self, since: datetime) -> list[SnoozedDose]:
        """Snoozes whose re-reminder is due at or after `since`, for patients with a verified email."""
        ...


class NotificationLogStore(Protocol):
    async def claim(self, kind: str, patient_id: str, ref_id: str, window_key: str, at: datetime) -> int | None:
        """Insert the log row; its id, or None if (kind, ref_id, window_key) was already there."""
        ...

    async def record_sent(self, log_id: int, provider_message_id: str | None) -> None: ...
    async def release(self, log_id: int) -> None:
        """Delete a claim whose send failed, so a later run retries it."""
        ...
    async def count_since(self, since: datetime) -> int: ...


class PreferenceStore(Protocol):
    async def get(self, patient_id: str) -> Preferences: ...
    async def get_many(self, patient_ids: set[str]) -> dict[str, Preferences]: ...
    async def update(self, patient_id: str, appointment_emails: bool | None = None,
                     dose_emails: bool | None = None) -> Preferences: ...


# --- message content ---

def _visit_label(visit_type: str | None) -> str:
    return (visit_type or "follow-up").replace("_", "-").strip() or "follow-up"


def _fmt(d: date | None) -> str:
    return d.strftime("%a %d %b %Y") if d else ""


def build_appointment_email(item: AppointmentDue, unsubscribe_link: str) -> VerificationEmail:
    start = item.window_start or item.visit_date
    window = _fmt(start) if not item.window_end or item.window_end == start else f"{_fmt(start)} to {_fmt(item.window_end)}"
    text = (
        f"Reminder: your {_visit_label(item.visit_type)} visit is coming up.\n\n"
        f"Visit date: {_fmt(item.visit_date)}\n"
        f"Visit window: {window}\n\n"
        f"{DISCLAIMER}\n\n"
        f"Stop visit reminders: {unsubscribe_link}\n"
    )
    return VerificationEmail(to=item.email, subject="Visit reminder from PredictiveCare", text=text,
                             link=unsubscribe_link)


def build_dose_email(to: str, medication_name: str, dosage: str | None, portal_link: str,
                     unsubscribe_link: str) -> VerificationEmail:
    dose = f"{medication_name} {dosage}".strip() if dosage else medication_name
    text = (
        f"Time for your dose: {dose}\n\n"
        f"Tell us whether you took it: {portal_link}\n\n"
        f"{DISCLAIMER}\n\n"
        f"Stop dose reminders: {unsubscribe_link}\n"
    )
    return VerificationEmail(to=to, subject="Dose reminder from PredictiveCare", text=text, link=unsubscribe_link)


TIER_LINES = {
    "w15": "Reminder: your dose of {dose} is due at {at}, in 15 minutes.",
    "w5": "Reminder: your dose of {dose} is due at {at}, in 5 minutes.",
    "missed": "Missed dose: we have no answer yet for your {at} dose of {dose}.",
}
TIER_SUBJECTS = {"w15": "Dose in 15 minutes", "w5": "Dose in 5 minutes", "missed": "Missed dose"}


def build_tier_email(tier: str, to: str, medication_name: str, dosage: str | None, dose_at: str, portal_link: str,
                     unsubscribe_link: str) -> VerificationEmail:
    dose = f"{medication_name} {dosage}".strip() if dosage else medication_name
    text = (
        f"{TIER_LINES[tier].format(dose=dose, at=dose_at)}\n\n"
        f"Tell us whether you took it: {portal_link}\n\n"
        f"{DISCLAIMER}\n\n"
        f"Stop dose reminders: {unsubscribe_link}\n"
    )
    return VerificationEmail(to=to, subject=f"{TIER_SUBJECTS[tier]} (PredictiveCare)", text=text,
                             link=unsubscribe_link)


def parse_hhmm(value: str | None) -> time | None:
    try:
        hours, minutes = (value or "").strip().split(":")[:2]
        return time(int(hours), int(minutes))
    except (ValueError, TypeError):
        return None


# --- the job ---

@dataclass
class NotifyReport:
    sent: int = 0
    already_sent: int = 0
    skipped_reserved: int = 0
    skipped_preference: int = 0
    failed: int = 0
    cap: int = DEFAULT_DAILY_CAP
    sent_today: int = 0
    cap_reached: bool = False
    by_kind: dict = field(default_factory=lambda: {KIND_APPOINTMENT: 0, KIND_DOSE: 0})

    def as_dict(self) -> dict:
        return dict(self.__dict__)


class _CapReached(Exception):
    pass


class NotificationService:
    def __init__(self, source: NotificationSource, log: NotificationLogStore, preferences: PreferenceStore,
                 sender: EmailSender, signer: UnsubscribeSigner, app_url: str = DEFAULT_APP_URL,
                 cap: int = DEFAULT_DAILY_CAP, tz: ZoneInfo | None = None, tiers: bool = False):
        self.source, self.log, self.preferences, self.sender, self.signer = source, log, preferences, sender, signer
        self.tiers = tiers
        self.app_url = app_url.rstrip("/")
        self.cap = cap
        self.tz = tz or ZoneInfo("UTC")
        self._lock = asyncio.Lock()

    def unsubscribe_link(self, patient_id: str, kind: str) -> str:
        return f"{self.app_url}/notifications/unsubscribe?{urlencode({'token': self.signer.sign(patient_id, kind)})}"

    def portal_link(self) -> str:
        return f"{self.app_url}/portal"

    async def send_due_notifications(self, now: datetime | None = None) -> NotifyReport:
        now = (now or datetime.now(UTC)).astimezone(UTC)
        async with self._lock:  # one run at a time per worker; the UNIQUE claim covers other workers
            day_start = datetime.combine(now.date(), time(0), tzinfo=UTC)
            report = NotifyReport(cap=self.cap)
            report.sent_today = await self.log.count_since(day_start)
            try:
                await self._appointments(now, report)
                await self._doses(now, report)
            except _CapReached:
                report.cap_reached = True
                logger.warning("notify cap_reached cap=%d sent_today=%d", self.cap, report.sent_today)
            logger.info("notify run sent=%d already=%d reserved=%d preference=%d failed=%d cap_reached=%s",
                        report.sent, report.already_sent, report.skipped_reserved, report.skipped_preference,
                        report.failed, report.cap_reached)
            return report

    async def _appointments(self, now: datetime, report: NotifyReport) -> None:
        local_now = now.astimezone(self.tz)
        items = await self.source.approved_appointments(local_now.date(), (local_now + APPOINTMENT_LEAD).date())
        prefs = await self.preferences.get_many({i.patient_id for i in items})
        for item in sorted(items, key=lambda i: (i.visit_date, i.recommendation_id)):
            visit_at = datetime.combine(item.visit_date, APPOINTMENT_HOUR, tzinfo=self.tz)
            if not (visit_at - APPOINTMENT_LEAD <= now < visit_at):
                continue
            if not prefs.get(item.patient_id, Preferences()).appointment_emails:
                report.skipped_preference += 1
                continue
            message = build_appointment_email(item, self.unsubscribe_link(item.patient_id, KIND_APPOINTMENT))
            await self._deliver(KIND_APPOINTMENT, item.patient_id, item.recommendation_id,
                                item.visit_date.isoformat(), message, now, report)

    async def _doses(self, now: datetime, report: NotifyReport) -> None:
        local_now = now.astimezone(self.tz)
        # answered_days are read only for the tiers (NOTIFY_DOSE_TIERS); the dose-time email does not need them
        schedules = await (self.source.dose_schedules(with_answers=True) if self.tiers else self.source.dose_schedules())
        prefs = await self.preferences.get_many({s.patient_id for s in schedules})
        due = []
        for med in schedules:
            for slot, raw in ((1, med.reminder_time_1), (2, med.reminder_time_2)):
                at = parse_hhmm(raw)
                if at is None:
                    continue
                for day in (local_now.date(), local_now.date() - timedelta(days=1)):  # a window past midnight
                    dose_at = datetime.combine(day, at, tzinfo=self.tz)
                    if dose_at <= now < dose_at + DOSE_WINDOW:
                        due.append((dose_at, med, slot, day))
        for _dose_at, med, slot, day in sorted(due, key=lambda d: (d[0], d[1].medication_id, d[2])):
            if not prefs.get(med.patient_id, Preferences()).dose_emails:
                report.skipped_preference += 1
                continue
            message = build_dose_email(med.email, med.medication_name, med.dosage, self.portal_link(),
                                       self.unsubscribe_link(med.patient_id, KIND_DOSE))
            await self._deliver(KIND_DOSE, med.patient_id, f"{med.medication_id}:{slot}", day.isoformat(),
                                message, now, report)
        if self.tiers:
            await self._dose_tiers(now, local_now, schedules, prefs, report)
        # FR-3.2.2: a snoozed dose is reminded once more, from its remind_at until DOSE_WINDOW later
        snoozes = await self.source.snoozed_doses(now - DOSE_WINDOW)
        snooze_prefs = await self.preferences.get_many({s.patient_id for s in snoozes})
        for sn in sorted(snoozes, key=lambda s: (s.remind_at, s.snooze_id)):
            if not (sn.remind_at <= now < sn.remind_at + DOSE_WINDOW):
                continue
            if not snooze_prefs.get(sn.patient_id, Preferences()).dose_emails:
                report.skipped_preference += 1
                continue
            message = build_dose_email(sn.email, sn.medication_name, sn.dosage, self.portal_link(),
                                       self.unsubscribe_link(sn.patient_id, KIND_DOSE))
            await self._deliver(KIND_DOSE, sn.patient_id, f"snooze:{sn.snooze_id}", sn.remind_at.date().isoformat(),
                                message, now, report)

    async def _dose_tiers(self, now: datetime, local_now: datetime, schedules: list[DoseSchedule], prefs: dict,
                          report: NotifyReport) -> None:
        """FR-3.2.1: each tier of each dose once, only inside its own window (DOSE_TIERS)."""
        due = []
        for med in schedules:
            for slot, raw in ((1, med.reminder_time_1), (2, med.reminder_time_2)):
                at = parse_hhmm(raw)
                if at is None:
                    continue
                # the dose may be tomorrow (a 15-minute reminder before midnight) or yesterday (a missed alert after it)
                for day in (local_now.date() + timedelta(days=1), local_now.date(), local_now.date() - timedelta(days=1)):
                    dose_at = datetime.combine(day, at, tzinfo=self.tz)
                    # answers are stored on the server's date (adherence_events.event_date = date.today() when the
                    # answer is recorded), so the dose is looked up on the server's date of its own moment
                    answered = dose_at.astimezone().date() in med.answered_days
                    for tier, start, end in DOSE_TIERS:
                        if dose_at + start <= now < dose_at + end and not answered:
                            due.append((dose_at + start, med, slot, day, tier, at))
        for _when, med, slot, day, tier, at in sorted(due, key=lambda d: (d[0], d[1].medication_id, d[2], d[4])):
            if not prefs.get(med.patient_id, Preferences()).dose_emails:
                report.skipped_preference += 1
                continue
            message = build_tier_email(tier, med.email, med.medication_name, med.dosage, at.strftime("%H:%M"),
                                       self.portal_link(), self.unsubscribe_link(med.patient_id, KIND_DOSE))
            await self._deliver(KIND_DOSE, med.patient_id, f"{med.medication_id}:{slot}:{tier}", day.isoformat(),
                                message, now, report)

    async def _deliver(self, kind: str, patient_id: str, ref_id: str, window_key: str, message: VerificationEmail,
                       now: datetime, report: NotifyReport) -> None:
        ref = email_ref(message.to)
        if is_reserved_address(message.to):
            report.skipped_reserved += 1
            return
        if report.sent_today >= self.cap:
            raise _CapReached()
        log_id = await self.log.claim(kind, patient_id, ref_id, window_key, now)
        if log_id is None:
            report.already_sent += 1
            return
        try:
            sent = await asyncio.to_thread(self.sender.send, message)
        except EmailSendError as exc:
            await self.log.release(log_id)
            report.failed += 1
            logger.warning("notify send_failed kind=%s to_ref=%s error=%s", kind, ref, exc)
            return
        await self.log.record_sent(log_id, sent.message_id)
        report.sent += 1
        report.sent_today += 1
        report.by_kind[kind] += 1
        logger.info("notify sent kind=%s to_ref=%s log_id=%s provider=%s", kind, ref, log_id, sent.provider)


def signer_from_env(env: Mapping[str, str] | None = None) -> UnsubscribeSigner:
    """NOTIFY_SIGNING_KEY, else JWT_SECRET (a derived key either way)."""
    env = os.environ if env is None else env
    secret = env.get("NOTIFY_SIGNING_KEY") or env.get("JWT_SECRET")
    if not secret:
        from app.config import get_settings
        secret = get_settings().jwt_secret
    return UnsubscribeSigner(secret)


def app_url_from_env(env: Mapping[str, str] | None = None) -> str:
    env = os.environ if env is None else env
    return (env.get("NOTIFY_APP_URL") or DEFAULT_APP_URL).strip().rstrip("/")

