"""FR-3.2.3 and FR-3.2.4, asymmetric evidence behind TRUST_YES_REQUIRES_BACKING (off by default).

A "No" or a missed dose counts against adherence at once and never needs a clinician; with the setting on, a "Yes"
counts as taken in the trust score's rates only with a refill, a pill-box record or a clinician's confirmation, and
the trust score alone never marks it clinician_verified. With the setting off everything is as before.
"""
import asyncio
import uuid
from contextlib import asynccontextmanager
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.config import get_settings
from app.data.models_adherence import DoseVerification
from app.data.models_pg import AdherenceEvent
from app.services import reminders
from app.services import trust_score as ts

PID = "00000000-0000-0000-0000-000000000001"


@pytest.fixture
def backing(monkeypatch):
    def set_to(on: bool):
        monkeypatch.setattr(get_settings(), "trust_yes_requires_backing", on)
    return set_to


class _AnswerSession:
    """Fake session for record_patient_response: every query returns the given trust score."""

    def __init__(self, trust):
        self.trust, self.added = trust, []

    def add(self, obj):
        self.added.append(obj)

    async def execute(self, *_a, **_k):
        return SimpleNamespace(first=lambda: SimpleNamespace(score=self.trust))

    async def flush(self):
        for i, obj in enumerate(self.added):
            if isinstance(obj, DoseVerification):
                obj.id = 40 + i


def _answer(monkeypatch, trust, response):
    session = _AnswerSession(trust)

    @asynccontextmanager
    async def fake_session():
        yield session

    monkeypatch.setattr(reminders, "get_session", fake_session)
    result = asyncio.run(reminders.record_patient_response(PID, "metformin", response))
    [event] = [o for o in session.added if isinstance(o, AdherenceEvent)]
    reviews = [o for o in session.added if isinstance(o, DoseVerification)]
    return result, event, reviews


def test_the_setting_is_off_by_default():
    from app.config import Settings
    assert Settings().trust_yes_requires_backing is False


@pytest.mark.parametrize("on", [False, True])
@pytest.mark.parametrize("trust", [0.1, 0.5, 0.7, 0.95])
@pytest.mark.parametrize("response", ["NO", "NO_RESPONSE"])
def test_a_no_never_needs_review(monkeypatch, backing, on, trust, response):
    backing(on)
    result, event, reviews = _answer(monkeypatch, trust, response)
    assert reviews == [] and "flag" not in result and "verification" not in result
    assert event.taken is False and event.clinician_verified is False and result["taken"] is False


def test_a_high_trust_yes_is_confirmed_on_trust_alone_only_with_the_setting_off(monkeypatch, backing):
    backing(False)
    _, event, reviews = _answer(monkeypatch, 0.9, "YES")
    assert event.taken is True and event.clinician_verified is True and reviews == []   # as on main
    backing(True)
    result, event, reviews = _answer(monkeypatch, 0.9, "YES")
    # still recorded as the patient's Yes, but not confirmed without a refill, pill box or clinician
    assert event.taken is True and event.clinician_verified is False and reviews == []
    assert result["clinician_verified"] is False


def test_a_low_trust_yes_still_waits_for_review_with_the_setting_on(monkeypatch, backing):
    backing(True)
    result, event, [review] = _answer(monkeypatch, 0.4, "YES")
    assert event.taken is False and review.status in (None, "pending") and result["verification"] == "unverified"


def test_the_off_rate_expression_is_the_one_on_main():
    assert ts.dose_value_sql(False) == "(CASE WHEN COALESCE(patient_response = 'YES', taken) THEN 1.0 ELSE 0.0 END)"
    on = ts.dose_value_sql(True)
    assert "smart_pillbox" in on and "pharmacy_refills" in on and "dose_verifications" in on
    assert "ELSE" not in on   # an unbacked Yes is NULL, so AVG leaves it out


class _ScoreSession:
    def __init__(self, row):
        self.row, self.calls, self.added = row, 0, []

    async def execute(self, *_a, **_k):
        self.calls += 1
        if self.calls == 1:
            return SimpleNamespace(first=lambda: self.row)
        return iter([(True,), (False,)])

    def add(self, obj):
        self.added.append(obj)


def _score(monkeypatch, row):
    session = _ScoreSession(row)

    @asynccontextmanager
    async def fake_session():
        yield session

    monkeypatch.setattr(ts, "get_session", fake_session)
    return asyncio.run(ts.compute_trust_score(PID, "metformin"))


def test_components_name_the_unbacked_yes_only_with_the_setting_on(monkeypatch, backing):
    row = SimpleNamespace(rate_30d=1.0, rate_60d=0.5, rate_90d=0.7, avg_latency=15, latency_stddev=5,
                          total_events=90, refill_ratio=1.0, refill_count=3, unbacked_yes_90d=12)
    backing(False)
    off = _score(monkeypatch, row)
    assert "unbacked_yes_90d" not in off["components"] and "yes_requires_backing" not in off["components"]
    backing(True)
    on = _score(monkeypatch, row)
    assert on["components"]["unbacked_yes_90d"] == 12 and on["components"]["yes_requires_backing"] is True
    assert on["score"] == off["score"]   # the same rates give the same score: only the SQL rates differ


@pytest.mark.postgres
def test_only_a_backed_yes_counts_with_the_setting_on(pg_db, backing):
    from sqlalchemy import text
    pid = uuid.uuid4()
    today = date.today()
    with pg_db.sync.begin() as conn:
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, age) VALUES (:p, 'A', 'B', 70)"),
                     {"p": pid})
        # a 30-day supply picked up 5 days ago covers days 0 to 5 (refill day included, today included)
        conn.execute(text("INSERT INTO pharmacy_refills (refill_id, patient_id, medication_name, refill_date, "
                          "supply_days, expected_gap_days, actual_gap_days) VALUES (:r, :p, 'metformin', :d, 30, 30, "
                          "30)"), {"r": uuid.uuid4(), "p": pid, "d": today - timedelta(days=5)})

        def dose(day, response, taken, source="app"):
            eid = uuid.uuid4()
            conn.execute(text("INSERT INTO adherence_events (event_id, patient_id, medication_name, event_date, taken, "
                              "patient_response, source) VALUES (:e, :p, 'metformin', :d, :t, :r, :s)"),
                         {"e": eid, "p": pid, "d": today - timedelta(days=day), "t": taken, "r": response, "s": source})
            return eid

        # a 10-day supply picked up 40 days ago covers days 40 to 31; day 30 is its end, not covered
        conn.execute(text("INSERT INTO pharmacy_refills (refill_id, patient_id, medication_name, refill_date, "
                          "supply_days, expected_gap_days, actual_gap_days) VALUES (:r, :p, 'metformin', :d, 10, 10, "
                          "10)"), {"r": uuid.uuid4(), "p": pid, "d": today - timedelta(days=40)})

        def review(eid, day, status):
            conn.execute(text("INSERT INTO dose_verifications (event_id, patient_id, medication_name, event_date, "
                              "flag, status, created_at) VALUES (:e, :p, 'metformin', :d, 'unverified_low_confidence', "
                              ":s, now())"), {"e": eid, "p": pid, "d": today - timedelta(days=day), "s": status})

        for day in (0, 1):                      # 2 Yes covered by the refill
            dose(day, "YES", True)
        dose(3, "NO", False)                    # a No on a refill-covered day still counts as not taken
        review(dose(4, "YES", False), 4, "rejected")   # a Yes a clinician rejected, on a refill-covered day
        for day in (10, 11, 12):                # 3 Yes from a pill box
            dose(day, "YES", True, "smart_pillbox")
        for day in (13, 14, 15):                # 3 Yes with no backing
            dose(day, "YES", True)
        for day in (16, 17, 18):                # 3 not taken: a No, a missed dose, a No
            dose(day, ["NO", "NO_RESPONSE", "NO"][day - 16], False)
        review(dose(19, "YES", False), 19, "confirmed")   # a low-trust Yes a clinician then confirmed
        dose(30, "YES", True)                   # the day the older supply ran out: not covered
        dose(31, "YES", True)                   # the older supply's last day: covered (90-day window only)

    backing(False)
    off = pg_db.run(ts.compute_trust_score(str(pid), "metformin"))
    # as on main: every Yes claim counts (the window includes its first day, so day 30 is in the 30-day rate)
    assert off["components"]["rate_30d"] == round(11 / 15, 3)
    assert off["components"]["historical_rate_90d"] == round(12 / 16, 3)
    assert "unbacked_yes_90d" not in off["components"]

    backing(True)
    on = pg_db.run(ts.compute_trust_score(str(pid), "metformin"))
    # 30 days: backed days 0, 1, 10, 11, 12, 19 count 1; days 3, 4 (rejected), 16, 17, 18 count 0; the unbacked
    # Yes on days 13, 14, 15 and 30 are left out. 90 days adds day 31, covered by the older refill.
    assert on["components"]["rate_30d"] == round(6 / 11, 3)
    assert on["components"]["historical_rate_90d"] == round(7 / 12, 3)
    assert on["components"]["unbacked_yes_90d"] == 4
    assert on["score"] < off["score"]
