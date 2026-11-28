"""Reminder emails: once per window, the daily cap, demo domains, preferences, unsubscribe, content, logs."""
import asyncio
import logging
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from app.services import notifications as nt
from app.services.email_sender import ConsoleEmailSender, EmailSendError
from app.services.notifications import (
    AppointmentDue,
    DoseSchedule,
    NotificationService,
    Preferences,
    UnsubscribeSigner,
    is_reserved_address,
)
from tests.conftest import auth_header
from tests.notifications_fakes import InMemoryLog, InMemoryPreferences, InMemorySource
from tests.onboarding_fakes import RecordingSender

P1 = "00000000-0000-4000-8000-000000000001"
P2 = "00000000-0000-4000-8000-000000000002"
REC = "11111111-1111-4111-8111-111111111111"
MED = "22222222-2222-4222-8222-222222222222"
EMAIL1 = "pat.one@mailbox.org"
EMAIL2 = "pat.two@mailbox.org"
VISIT = date(2026, 12, 3)
SECRET = "unit-test-signing-secret"


def run(coro):
    return asyncio.run(coro)


def at(day: date, hh: int, mm: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=UTC)


def appointment(rec=REC, patient=P1, email=EMAIL1, visit=VISIT):
    return AppointmentDue(recommendation_id=rec, patient_id=patient, email=email, visit_type="follow_up",
                          visit_date=visit, window_start=visit, window_end=visit + timedelta(days=11))


def dose(med=MED, patient=P1, email=EMAIL1, t1="08:00", t2="20:00"):
    return DoseSchedule(medication_id=med, patient_id=patient, email=email, medication_name="Metformin",
                        dosage="500 mg", reminder_time_1=t1, reminder_time_2=t2)


def make(appointments=(), doses=(), prefs=None, sender=None, cap=250, tz="UTC"):
    parts = {"source": InMemorySource(list(appointments), list(doses)), "log": InMemoryLog(),
             "preferences": InMemoryPreferences(prefs), "sender": sender or RecordingSender()}
    service = NotificationService(signer=UnsubscribeSigner(SECRET), app_url="https://app.example.org",
                                  cap=cap, tz=ZoneInfo(tz), **parts)
    return service, parts


DOSE_ON = {P1: Preferences(dose_emails=True), P2: Preferences(dose_emails=True)}


# --- appointment reminders ---

def test_appointment_reminder_goes_out_24_hours_before_and_only_once():
    service, parts = make([appointment()])
    visit_at = at(VISIT, 9)
    assert run(service.send_due_notifications(visit_at - timedelta(hours=25))).sent == 0
    first = run(service.send_due_notifications(visit_at - timedelta(hours=24)))
    assert first.sent == 1 and first.by_kind["appointment"] == 1
    for minutes in (15, 30, 600):
        again = run(service.send_due_notifications(visit_at - timedelta(hours=24) + timedelta(minutes=minutes)))
        assert again.sent == 0 and again.already_sent == 1
    assert run(service.send_due_notifications(visit_at)).sent == 0  # the visit has started
    assert len(parts["sender"].sent) == 1
    (row,) = parts["log"].rows.values()
    assert (row["kind"], row["ref_id"], row["window_key"]) == ("appointment", REC, VISIT.isoformat())
    assert row["provider_message_id"] == "m1"


def test_a_rescheduled_visit_gets_a_new_reminder():
    service, parts = make([appointment()])
    run(service.send_due_notifications(at(VISIT, 9) - timedelta(hours=12)))
    later = VISIT + timedelta(days=2)
    parts["source"].appointments = [appointment(visit=later)]
    assert run(service.send_due_notifications(at(later, 9) - timedelta(hours=12))).sent == 1


def test_appointment_content_has_visit_type_window_and_disclaimer_only():
    service, parts = make([appointment()])
    run(service.send_due_notifications(at(VISIT, 8)))
    (message,) = parts["sender"].sent
    assert message.to == EMAIL1
    assert "follow-up" in message.text and "Thu 03 Dec 2026 to Mon 14 Dec 2026" in message.text
    assert "synthetic demo" in message.text
    assert "/notifications/unsubscribe?token=" in message.text
    for clinical in ("readmission", "probability", "risk", "diagnos", "%"):
        assert clinical not in message.text.lower()


# --- dose reminders ---

def test_dose_emails_are_opt_in():
    service, parts = make(doses=[dose()])
    report = run(service.send_due_notifications(at(VISIT, 8, 5)))
    assert report.sent == 0 and report.skipped_preference == 1 and parts["sender"].sent == []


def test_dose_reminder_once_per_dose_per_day():
    service, parts = make(doses=[dose()], prefs=DOSE_ON)
    assert run(service.send_due_notifications(at(VISIT, 7, 59))).sent == 0
    assert run(service.send_due_notifications(at(VISIT, 8, 0))).sent == 1
    assert run(service.send_due_notifications(at(VISIT, 8, 15))).already_sent == 1
    assert run(service.send_due_notifications(at(VISIT, 8, 45))).sent == 0  # window over
    assert run(service.send_due_notifications(at(VISIT, 20, 10))).sent == 1  # second dose
    assert run(service.send_due_notifications(at(VISIT + timedelta(days=1), 8, 1))).sent == 1  # next day
    keys = sorted((r["ref_id"], r["window_key"]) for r in parts["log"].rows.values())
    assert keys == [(f"{MED}:1", "2026-12-03"), (f"{MED}:1", "2026-12-04"), (f"{MED}:2", "2026-12-03")]


def test_dose_times_are_read_in_notify_timezone():
    service, parts = make(doses=[dose(t1="08:00", t2=None)], prefs=DOSE_ON, tz="America/Chicago")
    assert run(service.send_due_notifications(at(VISIT, 8, 0))).sent == 0
    assert run(service.send_due_notifications(at(VISIT, 14, 0))).sent == 1  # 08:00 CST


def test_dose_window_crossing_midnight():
    service, _ = make(doses=[dose(t1="23:50", t2=None)], prefs=DOSE_ON)
    assert run(service.send_due_notifications(at(VISIT + timedelta(days=1), 0, 10))).sent == 1


def test_dose_email_has_medication_name_and_dose_only():
    rich = DoseSchedule(medication_id=MED, patient_id=P1, email=EMAIL1, medication_name="Lisinopril",
                        dosage="10 mg", reminder_time_1="08:00", reminder_time_2=None)
    service, parts = make(doses=[rich], prefs=DOSE_ON)
    run(service.send_due_notifications(at(VISIT, 8)))
    (message,) = parts["sender"].sent
    body = message.text
    assert "Lisinopril 10 mg" in body and "https://app.example.org/portal" in body
    stripped = body
    for allowed in ("Lisinopril 10 mg", "https://app.example.org/portal", nt.DISCLAIMER,
                    message.link, "Time for your dose:", "Tell us whether you took it:", "Stop dose reminders:"):
        stripped = stripped.replace(allowed, "")
    assert stripped.strip() == ""  # nothing else: no MRN, name, diagnosis, adherence or risk
    for absent in (P1, MED, "PC-", "risk", "adherence", "diagnos"):
        assert absent not in body
    assert "Lisinopril" not in message.subject


def test_unparseable_reminder_times_are_ignored():
    service, _ = make(doses=[dose(t1="soon", t2="25:99")], prefs=DOSE_ON)
    assert run(service.send_due_notifications(at(VISIT, 8))).sent == 0


# --- delivery rules ---

@pytest.mark.parametrize("address,reserved", [
    ("a@example.com", True), ("a@example.test", True), ("a@demo.test", True), ("a@x.invalid", True),
    ("a@example.org", True), ("a@sub.example.com", True), ("a@localhost", True), ("", True),
    ("a@mailbox.org", False), ("a@examples.com", False), ("a@gmail.com", False),
])
def test_reserved_domains(address, reserved):
    assert is_reserved_address(address) is reserved


def test_demo_domains_are_never_mailed():
    service, parts = make([appointment(email="patient1@example.test"), appointment(rec="r2", email="x@example.com")],
                          [dose(email="d@demo.invalid")], prefs=DOSE_ON)
    report = run(service.send_due_notifications(at(VISIT, 8)))
    assert report.sent == 0 and report.skipped_reserved == 3
    assert parts["sender"].sent == [] and parts["log"].rows == {}


def test_daily_cap_stops_cleanly_and_resumes_the_next_day():
    appts = [appointment(rec=f"rec-{i:02d}", email=f"p{i}@mailbox.org") for i in range(5)]
    service, parts = make(appts, cap=3)
    report = run(service.send_due_notifications(at(VISIT, 8)))
    assert report.sent == 3 and report.cap_reached and report.sent_today == 3
    again = run(service.send_due_notifications(at(VISIT, 8, 15)))
    assert again.sent == 0 and again.cap_reached
    assert len(parts["sender"].sent) == 3


def test_cap_counts_what_earlier_runs_sent_today():
    service, parts = make(doses=[dose(t1="08:00", t2="08:30")], prefs=DOSE_ON, cap=1)
    assert run(service.send_due_notifications(at(VISIT, 8, 0))).sent == 1
    blocked = run(service.send_due_notifications(at(VISIT, 8, 30)))
    assert blocked.sent == 0 and blocked.cap_reached
    tomorrow = run(service.send_due_notifications(at(VISIT + timedelta(days=1), 8, 0)))
    assert tomorrow.sent == 1


def test_cap_env_default_and_bad_values():
    assert nt.daily_cap({}) == 250
    assert nt.daily_cap({"NOTIFY_DAILY_CAP": "40"}) == 40
    assert nt.daily_cap({"NOTIFY_DAILY_CAP": "lots"}) == 250
    assert nt.daily_cap({"NOTIFY_DAILY_CAP": "-5"}) == 0


def test_a_failed_send_is_released_and_retried():
    class Flaky(RecordingSender):
        fail = True

        def send(self, message):
            if self.fail:
                raise EmailSendError("smtp send failed: SMTPServerDisconnected")
            return super().send(message)

    sender = Flaky()
    service, parts = make([appointment()], sender=sender)
    report = run(service.send_due_notifications(at(VISIT, 8)))
    assert report.failed == 1 and parts["log"].rows == {}
    sender.fail = False
    assert run(service.send_due_notifications(at(VISIT, 8, 15))).sent == 1


def test_concurrent_runs_send_once():
    service, parts = make([appointment()])

    async def both():
        await asyncio.gather(service.send_due_notifications(at(VISIT, 8)),
                             service.send_due_notifications(at(VISIT, 8)))
    run(both())
    assert len(parts["sender"].sent) == 1


def test_preferences_are_honoured():
    prefs = {P1: Preferences(appointment_emails=False, dose_emails=True), P2: Preferences(dose_emails=False)}
    service, parts = make([appointment(patient=P1), appointment(rec="r2", patient=P2, email=EMAIL2)],
                          [dose(patient=P1), dose(med="m2", patient=P2, email=EMAIL2)], prefs=prefs)
    report = run(service.send_due_notifications(at(VISIT, 8)))
    sent = sorted((m.to, m.subject) for m in parts["sender"].sent)
    assert sent == [(EMAIL1, "Dose reminder from PredictiveCare"), (EMAIL2, "Visit reminder from PredictiveCare")]
    assert report.skipped_preference == 2


def test_logs_and_report_carry_no_address_or_token(caplog):
    caplog.set_level(logging.DEBUG)
    service, parts = make([appointment()], [dose()], prefs=DOSE_ON, sender=ConsoleEmailSender())
    report = run(service.send_due_notifications(at(VISIT, 8)))
    assert report.sent == 2
    logs = "\n".join(r.getMessage() for r in caplog.records) + repr(report.as_dict())
    token = service.signer.sign(P1, "dose")
    for secret in (EMAIL1, token, token.split(".")[1], "Metformin"):
        assert secret not in logs


# --- unsubscribe tokens ---

def test_unsubscribe_tokens_verify_and_reject_tampering():
    signer = UnsubscribeSigner(SECRET)
    token = signer.sign(P1, "dose")
    assert signer.verify(token) == (P1, "dose")
    body, mac = token.split(".")
    forged = signer.sign(P2, "dose").split(".")[0] + "." + mac
    for bad in (forged, token + "x", "abc", "", "a.b.c", UnsubscribeSigner("other").sign(P1, "dose")):
        assert signer.verify(bad) is None
    with pytest.raises(ValueError):
        signer.sign(P1, "marketing")


# --- routes ---

@pytest.fixture()
def notify_routes(monkeypatch):
    from app.routers import notifications_ops as routes

    audits = []

    async def fake_audit(*args, **kwargs):
        audits.append((args, kwargs))

    monkeypatch.setattr("app.data.database_pg.log_audit", fake_audit)
    service, parts = make([appointment()], [dose()], prefs=dict(DOSE_ON))
    routes.set_notification_service(service)
    yield service, parts, audits
    routes.set_notification_service(None)


def test_unsubscribe_route(notify_routes):
    from app.routers import notifications_ops as routes

    service, parts, audits = notify_routes
    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)
    token = service.signer.sign(P1, "dose")
    r = client.post("/notifications/unsubscribe", json={"token": token})
    assert r.status_code == 200 and r.json()["status"] == "unsubscribed"
    assert parts["preferences"].rows[P1] == Preferences(appointment_emails=True, dose_emails=False)
    assert client.post("/notifications/unsubscribe", json={"token": token + "x"}).status_code == 400
    all_token = service.signer.sign(P2, "all")
    client.post("/notifications/unsubscribe", json={"token": all_token})
    assert parts["preferences"].rows[P2] == Preferences(appointment_emails=False, dose_emails=False)
    assert token not in repr(audits)
    report = run(service.send_due_notifications(at(VISIT, 8)))
    assert [m.subject for m in parts["sender"].sent] == ["Visit reminder from PredictiveCare"]
    assert report.skipped_preference == 1


def test_email_unsubscribe_link_works_end_to_end(notify_routes):
    from app.routers import notifications_ops as routes

    service, parts, _ = notify_routes
    run(service.send_due_notifications(at(VISIT, 8)))
    dose_mail = next(m for m in parts["sender"].sent if m.subject.startswith("Dose"))
    token = dose_mail.link.split("token=", 1)[1]
    from urllib.parse import unquote
    app = FastAPI()
    app.include_router(routes.router)
    r = TestClient(app).post("/notifications/unsubscribe", json={"token": unquote(token)})
    assert r.status_code == 200
    assert parts["preferences"].rows[P1].dose_emails is False


def test_ops_notify_needs_the_machine_token(client, admin_token, notify_routes):
    import app.services.auth as auth

    service, parts, audits = notify_routes
    with patch.object(auth.settings, "ops_token", ""):
        assert client.post("/ops/notify", headers={"Authorization": "Bearer x"}).status_code == 503
    with patch.object(auth.settings, "ops_token", "ops-notify-token-0123456789"):
        assert client.post("/ops/notify").status_code == 401
        assert client.post("/ops/notify", headers=auth_header(admin_token)).status_code == 401
        with patch("app.routers.notifications_ops.datetime") as fake_dt:
            fake_dt.now.return_value = at(VISIT, 8)
            r = client.post("/ops/notify", headers=auth_header("ops-notify-token-0123456789"))
            r2 = client.post("/ops/notify", headers=auth_header("ops-notify-token-0123456789"))
    assert r.status_code == 200 and r.json()["sent"] == 2
    assert r2.json()["sent"] == 0 and r2.json()["already_sent"] == 2
    assert any(a[0][:3] == ("ops-token", "machine", "send_notifications") for a in audits)
    assert EMAIL1 not in repr(audits)


def test_patient_preferences_routes(client, notify_routes, monkeypatch):
    import app.data.database_pg as db

    service, parts, _ = notify_routes

    async def account_patient_id(username):
        return P2 if username == "patient1" else None

    monkeypatch.setattr(db, "account_patient_id", account_patient_id)
    token = client.post("/auth/login", json={"username": "patient1", "password": "patient1"}).json()["token"]
    r = client.get("/notifications/preferences", headers=auth_header(token))
    assert r.json() == {"appointment_emails": True, "dose_emails": True}
    r = client.put("/notifications/preferences", json={"appointment_emails": False}, headers=auth_header(token))
    assert r.json() == {"appointment_emails": False, "dose_emails": True}
    assert parts["preferences"].rows[P2].appointment_emails is False


def test_preferences_are_for_patients_only(client, physician_token, notify_routes):
    assert client.get("/notifications/preferences", headers=auth_header(physician_token)).status_code == 403
    assert client.get("/notifications/preferences").status_code == 401


def test_default_preferences_are_appointments_on_doses_off():
    assert Preferences() == Preferences(appointment_emails=True, dose_emails=False)
