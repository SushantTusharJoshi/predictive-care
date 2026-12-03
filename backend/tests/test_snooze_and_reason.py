"""FR-3.2.2: "Snooze 10 min" is stored as a snooze with a re-reminder 10 minutes later (never as a missed dose), and
the optional free-text reason for a "No" is stored.

record_patient_response runs on a fake session, the route on the mocked database, the re-reminder email on the
in-memory notification fakes, and the whole path on a real Postgres (skipped without PC_TEST_DATABASE_URL).
"""
import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import pytest

from app.data.models_adherence import SNOOZE_MINUTES, DoseSnooze
from app.data.models_pg import AdherenceEvent
from app.services import reminders
from app.services.notifications import NotificationService, Preferences, SnoozedDose, UnsubscribeSigner
from tests.conftest import auth_header
from tests.notifications_fakes import InMemoryLog, InMemoryPreferences, InMemorySource
from tests.onboarding_fakes import RecordingSender

PID = "00000000-0000-0000-0000-000000000001"


class FakeSession:
    def __init__(self):
        self.added = []

    def add(self, obj):
        self.added.append(obj)

    async def execute(self, *_a, **_k):
        return SimpleNamespace(first=lambda: SimpleNamespace(score=0.9))

    async def flush(self):
        pass


def _record(monkeypatch, response, reason=None):
    session = FakeSession()

    @asynccontextmanager
    async def fake_session():
        yield session

    monkeypatch.setattr(reminders, "get_session", fake_session)
    result = asyncio.run(reminders.record_patient_response(PID, "metformin", response, reason=reason))
    return result, session.added


# ━━━ storing the answer ━━━

def test_snooze_is_a_snooze_with_a_re_reminder_not_a_missed_dose(monkeypatch):
    result, added = _record(monkeypatch, "SNOOZE")
    assert not [o for o in added if isinstance(o, AdherenceEvent)]
    [snooze] = [o for o in added if isinstance(o, DoseSnooze)]
    assert snooze.remind_at - snooze.snoozed_at == timedelta(minutes=SNOOZE_MINUTES) == timedelta(minutes=10)
    assert snooze.medication_name == "metformin"
    assert result["status"] == "snoozed" and result["taken"] is False and result["remind_in_minutes"] == 10


def test_the_reason_for_a_no_is_stored(monkeypatch):
    _, [event] = _record(monkeypatch, "NO", reason="Felt dizzy this morning")
    assert event.taken is False and event.reason_if_no == "Felt dizzy this morning"


def test_a_yes_stores_no_reason(monkeypatch):
    _, [event] = _record(monkeypatch, "YES", reason="ignored")
    assert event.reason_if_no is None


# ━━━ the route ━━━

def _respond(client, token, body):
    with patch("app.main.record_patient_response", new=AsyncMock(return_value={"status": "recorded"})) as rec, \
            patch("app.main.log_audit", new=AsyncMock()):
        resp = client.post(f"/patients/{PID}/respond", headers=auth_header(token), json=body)
    return resp, rec


def test_the_route_passes_the_reason_of_a_no(client, physician_token):
    resp, rec = _respond(client, physician_token,
                         {"medication_name": "metformin", "response": "NO", "reason": "  Ran out of pills  "})
    assert resp.status_code == 200
    assert rec.await_args.args == (PID, "metformin", "NO", None, "Ran out of pills")


@pytest.mark.parametrize("body", [
    {"medication_name": "metformin", "response": "YES", "reason": "a reason"},     # only a No has a reason
    {"medication_name": "metformin", "response": "MAYBE"},                          # not an answer
    {"medication_name": "metformin", "response": "NO", "reason": "x" * 501},       # too long
])
def test_bad_answers_are_refused(client, physician_token, body):
    resp, rec = _respond(client, physician_token, body)
    assert resp.status_code == 422
    rec.assert_not_awaited()


# ━━━ the re-reminder email ━━━

def test_a_snoozed_dose_is_reminded_once_ten_minutes_later():
    snoozed_at = datetime(2026, 12, 3, 8, 3, tzinfo=UTC)
    snooze = SnoozedDose(snooze_id=5, patient_id=PID, email="pat.one@mailbox.org", medication_name="Metformin",
                         dosage="500 mg", remind_at=snoozed_at + timedelta(minutes=10))
    sender = RecordingSender()
    log = InMemoryLog()
    service = NotificationService(source=InMemorySource(snoozes=[snooze]), log=log,
                                  preferences=InMemoryPreferences({PID: Preferences(dose_emails=True)}),
                                  sender=sender, signer=UnsubscribeSigner("unit-test-signing-secret"),
                                  app_url="https://app.example.org", tz=ZoneInfo("UTC"))
    run = asyncio.run
    assert run(service.send_due_notifications(snoozed_at + timedelta(minutes=5))).sent == 0     # not due yet
    assert run(service.send_due_notifications(snoozed_at + timedelta(minutes=12))).sent == 1
    assert run(service.send_due_notifications(snoozed_at + timedelta(minutes=27))).already_sent == 1
    [message] = sender.sent
    assert "Metformin 500 mg" in message.text
    [row] = log.rows.values()
    assert (row["kind"], row["ref_id"]) == ("dose", "snooze:5")


# ━━━ the whole path on Postgres ━━━

@pytest.mark.postgres
def test_snooze_and_reason_on_postgres(pg_db):
    import uuid

    from sqlalchemy import text

    from app.data.database_pg import add_adherence_reason_column
    from app.data.notifications_store import SqlNotificationSource

    pid = uuid.uuid4()
    with pg_db.sync.begin() as conn:
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, age) VALUES (:p, 'A', 'B', 70)"),
                     {"p": pid})
        conn.execute(text("INSERT INTO medications (medication_id, patient_id, medication_name, dosage, active, "
                          "reminder_time_1) VALUES (:m, :p, 'metformin', '500 mg', true, '08:00')"),
                     {"m": uuid.uuid4(), "p": pid})
        conn.execute(text("INSERT INTO patient_accounts (username, patient_id, email, email_verified_at) "
                          "VALUES ('pat@mailbox.org', :p, 'pat@mailbox.org', NOW())"), {"p": pid})
        assert add_adherence_reason_column(conn) == []   # init_db added it; a second run changes nothing

    snoozed = pg_db.run(reminders.record_patient_response(str(pid), "metformin", "SNOOZE"))
    assert snoozed["status"] == "snoozed"
    [item] = pg_db.run(reminders.get_patient_reminder_schedule(str(pid)))
    assert item["status"] == "snoozed"
    assert item["reminders"][-1]["type"] == "snooze_10min"
    due = pg_db.run(SqlNotificationSource().snoozed_doses(datetime.now(UTC)))
    assert [(d.medication_name, d.dosage) for d in due] == [("metformin", "500 mg")]

    pg_db.run(reminders.record_patient_response(str(pid), "metformin", "NO", reason="Felt dizzy"))
    # the answer ends the snooze: no re-reminder email after it
    assert pg_db.run(SqlNotificationSource().snoozed_doses(datetime.now(UTC))) == []
    with pg_db.sync.connect() as conn:
        rows = conn.execute(text("SELECT patient_response, taken, reason_if_no, event_date FROM adherence_events")).all()
    assert [tuple(r) for r in rows] == [("NO", False, "Felt dizzy", date.today())]   # the snooze is not a dose answer


# ━━━ the snooze time is shown in the dose times' clock (NOTIFY_TIMEZONE), not the server's UTC ━━━

def test_snooze_time_is_in_the_notify_timezone_not_server_utc(monkeypatch):
    monkeypatch.setenv("NOTIFY_TIMEZONE", "America/New_York")
    # 12:55 UTC is 07:55 in New York on 2026-12-03 (EST, UTC-5); the re-reminder at 13:05 UTC reads 08:05
    assert reminders._local_hhmm(datetime(2026, 12, 3, 13, 5)) == "08:05"
    monkeypatch.setenv("NOTIFY_TIMEZONE", "UTC")
    assert reminders._local_hhmm(datetime(2026, 12, 3, 13, 5)) == "13:05"


def test_snooze_reply_carries_the_re_reminder_time_in_that_clock(monkeypatch):
    monkeypatch.setenv("NOTIFY_TIMEZONE", "Asia/Kolkata")
    result, added = _record(monkeypatch, "SNOOZE")
    [snooze] = [o for o in added if isinstance(o, DoseSnooze)]
    expected = snooze.remind_at.replace(tzinfo=UTC).astimezone(ZoneInfo("Asia/Kolkata")).strftime("%H:%M")
    assert result["remind_at_time"] == expected


def test_todays_snoozes_start_at_midnight_in_the_notify_timezone(monkeypatch):
    monkeypatch.setenv("NOTIFY_TIMEZONE", "America/New_York")
    start = reminders._local_midnight_utc()
    local = start.replace(tzinfo=UTC).astimezone(ZoneInfo("America/New_York"))
    assert (local.hour, local.minute) == (0, 0)
    assert local.date() == datetime.now(ZoneInfo("America/New_York")).date()
