"""FR-3.2.1 tiers (NOTIFY_DOSE_TIERS): 15 and 5 minutes before the dose, the dose-time email, and a missed-dose email
10 minutes after while unanswered. Each tier once, only inside its own window; off by default."""
import asyncio
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.services import notifications as nt
from app.services.notifications import DoseSchedule, NotificationService, Preferences, UnsubscribeSigner
from tests.notifications_fakes import InMemoryLog, InMemoryPreferences, InMemorySource
from tests.onboarding_fakes import RecordingSender

P1 = "00000000-0000-4000-8000-000000000001"
MED = "22222222-2222-4222-8222-222222222222"
DAY = date(2026, 12, 3)
ON = {P1: Preferences(dose_emails=True)}


def at(hh, mm=0, day=DAY):
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=UTC)


def dose(t1="08:00", answered=()):
    return DoseSchedule(medication_id=MED, patient_id=P1, email="pat.one@mailbox.org", medication_name="Metformin",
                        dosage="500 mg", reminder_time_1=t1, reminder_time_2=None, answered_days=frozenset(answered))


def make(doses, tiers=True, prefs=ON, tz="UTC", cap=250):
    parts = {"source": InMemorySource([], list(doses)), "log": InMemoryLog(), "preferences": InMemoryPreferences(prefs),
             "sender": RecordingSender()}
    return NotificationService(signer=UnsubscribeSigner("s"), app_url="https://app.example.org", cap=cap,
                               tz=ZoneInfo(tz), tiers=tiers, **parts), parts


def run(service, when):
    return asyncio.run(service.send_due_notifications(when))


def refs(parts):
    return sorted(r["ref_id"].rsplit(":", 1)[-1] for r in parts["log"].rows.values())


def test_a_5_minute_schedule_sends_each_tier_once_at_its_time():
    service, parts = make([dose()])
    sent = {}
    t = at(7, 40)
    while t <= at(9, 0):
        report = run(service, t)
        if report.sent:
            sent[t.strftime("%H:%M")] = [m.subject for m in parts["sender"].sent[-report.sent:]]
        t += timedelta(minutes=5)
    assert sent == {"07:45": ["Dose in 15 minutes (PredictiveCare)"], "07:55": ["Dose in 5 minutes (PredictiveCare)"],
                    "08:00": ["Dose reminder from PredictiveCare"], "08:10": ["Missed dose (PredictiveCare)"]}
    assert refs(parts) == ["1", "missed", "w15", "w5"]   # "1" is the existing dose-time claim, unchanged


def test_a_late_run_skips_a_tier_whose_moment_has_passed_instead_of_bunching():
    service, parts = make([dose()])
    assert run(service, at(7, 52)).sent == 1    # w15 (07:45 to 07:55)
    report = run(service, at(8, 7))             # w5's window (07:55 to 08:00) is over: only the dose-time email
    assert report.sent == 1 and parts["sender"].sent[-1].subject == "Dose reminder from PredictiveCare"
    assert "w5" not in refs(parts)


def test_missed_and_early_tiers_wait_for_no_answer():
    service, parts = make([dose(answered=[DAY])])
    for t in (at(7, 45), at(7, 55), at(8, 10), at(8, 30)):
        run(service, t)
    # an answered dose gets no 15 / 5 minute reminder and no missed-dose email; the dose-time email is unchanged
    assert refs(parts) == ["1"]


def test_each_tier_is_claimed_once_across_runs_and_days():
    service, parts = make([dose()])
    assert run(service, at(8, 12)).sent == 2           # dose-time and missed, both inside their windows
    assert run(service, at(8, 20)).already_sent == 2   # neither again
    run(service, at(7, 46, DAY + timedelta(days=1)))  # next day's w15 is a new claim
    keys = sorted((r["ref_id"].rsplit(":", 1)[-1], r["window_key"]) for r in parts["log"].rows.values())
    assert keys == [("1", "2026-12-03"), ("missed", "2026-12-03"), ("w15", "2026-12-04")]


def test_tiers_cross_midnight_both_ways():
    service, parts = make([dose(t1="00:05")])
    assert run(service, at(23, 52, DAY)).sent == 1     # w15 for tomorrow's 00:05 dose
    assert parts["log"].rows[1]["window_key"] == "2026-12-04"
    service, parts = make([dose(t1="23:55")])
    run(service, at(0, 6, DAY + timedelta(days=1)))   # the missed alert for yesterday's 23:55 dose
    assert ("missed", "2026-12-03") in {(r["ref_id"].rsplit(":", 1)[-1], r["window_key"])
                                         for r in parts["log"].rows.values()}


def test_a_new_york_evening_dose_answered_after_utc_midnight_gets_no_missed_email():
    # 20:00 in New York on Dec 3 is 01:00 UTC on Dec 4. A Yes at 20:02 New York time is stored with the server's
    # date (date.today() on the host), here the Dec 4 date. The tiers must look the dose up on that same clock.
    answered_at = datetime(2026, 12, 4, 1, 2, tzinfo=UTC)
    service, parts = make([dose(t1="20:00", answered=[answered_at.astimezone().date()])], tz="America/New_York")
    report = run(service, datetime(2026, 12, 4, 1, 12, tzinfo=UTC))   # 20:12 New York, the missed-dose moment
    assert "missed" not in refs(parts)
    assert [m.subject for m in parts["sender"].sent] == ["Dose reminder from PredictiveCare"]   # dose-time only
    assert report.sent == 1


def test_answers_are_read_only_when_the_tiers_are_on():
    on, on_parts = make([dose()])
    run(on, at(8, 0))
    off, off_parts = make([dose()], tiers=False)
    run(off, at(8, 0))
    assert on_parts["source"].with_answers_calls == [True] and off_parts["source"].with_answers_calls == [False]


def test_dose_times_are_read_in_notify_timezone():
    service, parts = make([dose()], tz="America/New_York")
    assert run(service, at(7, 45)).sent == 0          # 02:45 in New York
    assert run(service, at(12, 45)).sent == 1         # 07:45 in New York: 15 minutes before 08:00


def test_off_by_default_and_from_the_environment():
    service, parts = make([dose()], tiers=False)
    for t in (at(7, 45), at(7, 55), at(8, 10)):
        run(service, t)
    assert refs(parts) == ["1"]
    assert NotificationService.__init__.__defaults__[-1] is False
    assert nt.dose_tiers_enabled({}) is False and nt.dose_tiers_enabled({"NOTIFY_DOSE_TIERS": "true"}) is True
    assert nt.dose_tiers_enabled({"NOTIFY_DOSE_TIERS": "no"}) is False


def test_tiers_respect_preferences_and_the_daily_cap():
    service, parts = make([dose()], prefs={})
    assert run(service, at(7, 45)).skipped_preference == 1 and parts["sender"].sent == []
    service, parts = make([dose()], cap=1)
    run(service, at(7, 45))
    assert run(service, at(7, 55)).cap_reached is True


def test_tier_email_content():
    m = nt.build_tier_email("missed", "a@mailbox.org", "Metformin", "500 mg", "08:00", "https://x/portal", "https://u")
    assert "Missed dose: we have no answer yet for your 08:00 dose of Metformin 500 mg." in m.text
    assert "https://x/portal" in m.text and "Stop dose reminders: https://u" in m.text
    assert nt.DISCLAIMER in m.text


@pytest.mark.postgres
def test_answered_days_come_from_adherence_events(pg_db):
    import uuid

    from sqlalchemy import text

    from app.data.notifications_store import SqlNotificationSource
    pid, mid = uuid.uuid4(), uuid.uuid4()
    with pg_db.sync.begin() as conn:
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, age) VALUES (:p, 'A', 'B', 70)"),
                     {"p": pid})
        conn.execute(text("INSERT INTO patient_accounts (username, patient_id, email, email_verified_at) "
                          "VALUES ('tier.patient', :p, 'tier.patient@mailbox.org', NOW())"), {"p": pid})
        conn.execute(text("INSERT INTO medications (medication_id, patient_id, medication_name, active, reminder_time_1) "
                          "VALUES (:m, :p, 'metformin', true, '08:00')"), {"m": mid, "p": pid})
        for d, resp, taken in ((0, "NO", False), (1, "SNOOZE", False), (2, "YES", False)):
            conn.execute(text("INSERT INTO adherence_events (event_id, patient_id, medication_name, event_date, taken, "
                              "patient_response) VALUES (:e, :p, 'metformin', CURRENT_DATE - :d, :t, :r)"),
                         {"e": uuid.uuid4(), "p": pid, "d": d, "t": taken, "r": resp})
    [med] = [m for m in pg_db.run(SqlNotificationSource().dose_schedules(with_answers=True))
             if m.patient_id == str(pid)]
    # with the tiers off the subquery is not run at all
    [plain] = [m for m in pg_db.run(SqlNotificationSource().dose_schedules()) if m.patient_id == str(pid)]
    assert plain.answered_days == frozenset()
    today = date.today()
    # a No and a Yes are answers; a snooze is not
    assert med.answered_days == frozenset({today, today - timedelta(days=2)})
