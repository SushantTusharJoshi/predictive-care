"""FR-3.2.3 device signal behind TRUST_DEVICE_SIGNAL (off by default; app/services/trust_device.py).

Off: no device query runs and every trust score is byte-identical to the code before the signal existed (GOLDEN was
produced by origin/main at 2a3c115 from the same fake rows). On: Yes days with wearable activity add at most 0.05.
"""
import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.config import Settings, get_settings
from app.services import trust_device as td
from app.services import trust_score as ts

PID = "00000000-0000-0000-0000-000000000001"

ROWS = [SimpleNamespace(rate_30d=1.0, rate_60d=0.5, rate_90d=0.7, avg_latency=15, latency_stddev=5, total_events=90,
                        refill_ratio=1.0, refill_count=3, unbacked_yes_90d=0),
        SimpleNamespace(rate_30d=0.4, rate_60d=0.45, rate_90d=0.5, avg_latency=2, latency_stddev=0.4, total_events=80,
                        refill_ratio=1.4, refill_count=2, unbacked_yes_90d=0)]
STREAKS = [[True] * 40, [True, False, True]]
# json.dumps(sort_keys=True) of [{"result": ..., "row": ...}] for ROWS and STREAKS, computed on origin/main (2a3c115)
GOLDEN = (
    '[{"result": {"action": "Gentle nudge interventions. Monitor weekly.", "classification": "occasional_skipper", '
    '"components": {"historical_rate_90d": 0.7, "rate_30d": 1.0, "rate_60d": 0.5, "refill_alignment": 1.0, '
    '"refill_ratio": 1.0, "response_pattern": 0.5, "streak_penalty": 0.15, "yes_streak": 40}, "score": 0.6}, '
    '"row": {"classification": "occasional_skipper", "components": {"historical_rate_90d": 0.7, "rate_30d": 1.0, '
    '"rate_60d": 0.5, "refill_alignment": 1.0, "refill_ratio": 1.0, "response_pattern": 0.5, "streak_penalty": 0.15, '
    '"yes_streak": 40}, "score": 0.6}}, {"result": {"action": "Escalate to care team. Flag all self-reports as '
    'Unverified.", "classification": "chronic_non_adherer", "components": {"historical_rate_90d": 0.5, '
    '"rate_30d": 0.4, "rate_60d": 0.45, "refill_alignment": 0.2, "refill_ratio": 1.4, "response_pattern": 0.04, '
    '"streak_penalty": 0.0, "yes_streak": 1}, "score": 0.311}, "row": {"classification": "chronic_non_adherer", '
    '"components": {"historical_rate_90d": 0.5, "rate_30d": 0.4, "rate_60d": 0.45, "refill_alignment": 0.2, '
    '"refill_ratio": 1.4, "response_pattern": 0.04, "streak_penalty": 0.0, "yes_streak": 1}, "score": 0.311}}]')


class _Session:
    """The trust score's queries in order: the rates row, the streak rows, then (only with the signal on) the
    device row."""

    def __init__(self, row, streak, device=None):
        self.row, self.streak, self.device, self.calls, self.added = row, streak, device, 0, []

    async def execute(self, *_a, **_k):
        self.calls += 1
        if self.calls == 1:
            return SimpleNamespace(first=lambda: self.row)
        if self.calls == 2:
            return iter([(t,) for t in self.streak])
        if self.calls == 3 and self.device is not None:
            return SimpleNamespace(first=lambda: self.device)
        raise AssertionError("unexpected query")

    def add(self, obj):
        self.added.append(obj)


def _compute(monkeypatch, row, streak, device=None):
    session = _Session(row, streak, device)

    @asynccontextmanager
    async def fake_session():
        yield session

    monkeypatch.setattr(ts, "get_session", fake_session)
    result = asyncio.run(ts.compute_trust_score(PID, "metformin"))
    stored = session.added[0]
    return result, {"score": stored.score, "classification": stored.classification, "components": stored.components}


@pytest.fixture
def signal(monkeypatch):
    def set_to(on: bool):
        monkeypatch.setattr(get_settings(), "trust_device_signal", on)
    return set_to


def test_the_setting_is_off_by_default():
    assert Settings().trust_device_signal is False


def test_off_every_score_is_byte_identical_to_before(monkeypatch, signal):
    signal(False)

    async def never(*_a, **_k):
        raise AssertionError("the device query must not run with the setting off")

    monkeypatch.setattr(td, "device_signal", never)
    out = []
    for row, streak in zip(ROWS, STREAKS, strict=True):
        result, stored = _compute(monkeypatch, row, streak)
        out.append({"result": result, "row": stored})
    assert json.dumps(out, sort_keys=True) == GOLDEN


def test_on_active_yes_days_raise_the_score_by_at_most_the_bonus(monkeypatch, signal):
    signal(True)
    result, stored = _compute(monkeypatch, ROWS[0], STREAKS[0], SimpleNamespace(covered=20, active=16))
    off = json.loads(GOLDEN)[0]["result"]
    assert result["score"] == round(off["score"] + 0.05 * 16 / 20, 3) == 0.64
    assert result["components"] == {**off["components"], "device_yes_days_covered": 20,
                                    "device_yes_days_active": 16, "device_bonus": 0.04}
    assert stored["components"] == result["components"] and stored["score"] == result["score"]


def test_on_too_little_coverage_changes_nothing_but_the_components(monkeypatch, signal):
    signal(True)
    result, _ = _compute(monkeypatch, ROWS[1], STREAKS[1], SimpleNamespace(covered=13, active=13))
    off = json.loads(GOLDEN)[1]["result"]
    assert result["score"] == off["score"] and result["classification"] == off["classification"]
    assert result["components"]["device_bonus"] == 0.0


@pytest.mark.parametrize("covered,active,expected", [(0, 0, 0.0), (13, 13, 0.0), (14, 0, 0.0), (14, 14, 0.05),
                                                     (20, 10, 0.025), (90, 90, 0.05)])
def test_bonus_is_bounded_and_never_negative(covered, active, expected):
    assert td.bonus(covered, active) == pytest.approx(expected)
    assert 0.0 <= td.bonus(covered, active) <= td.DEVICE_MAX_BONUS


def test_apply_clips_at_one():
    assert td.apply(0.98, {"device_yes_days_covered": 30, "device_yes_days_active": 30}) == 1.0
    assert td.apply(0.5, {"device_yes_days_covered": 13, "device_yes_days_active": 13}) == 0.5


# ---------- on a real Postgres ----------

def _seed(conn, med="metformin", wearable=True, today=None):
    """A patient with 30 days of doses: Yes on days 0 to 19, No on 20 to 29, plus a Yes 100 days back and a Yes for
    another medication. With `wearable`: a row every day 0 to 29 and day 100, at least 1,000 steps on days 0 to 15."""
    from sqlalchemy import text
    today = today or date.today()
    pid = uuid.uuid4()
    conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, age) VALUES (:p, 'A', 'B', 70)"),
                 {"p": pid})
    doses = [(d, med, d < 20) for d in range(30)] + [(100, med, True), (3, "lisinopril", True)]
    for d, m, yes in doses:
        conn.execute(text("INSERT INTO adherence_events (event_id, patient_id, medication_name, event_date, taken, "
                          "patient_response, response_latency_min) VALUES (:e, :p, :m, :d, :t, :r, :lat)"),
                     {"e": uuid.uuid4(), "p": pid, "m": m, "d": today - timedelta(days=d), "t": yes,
                      "r": "YES" if yes else "NO", "lat": 5 + d % 7})
    if wearable:
        for d in [*range(30), 100]:
            conn.execute(text("INSERT INTO wearable_daily (patient_id, day, steps, resting_hr, sleep_hours) "
                              "VALUES (:p, :d, :s, 65, 7.0)"),
                         {"p": pid, "d": today - timedelta(days=d), "s": 5000 if d < 16 else 300})
    return str(pid)


@pytest.mark.postgres
def test_off_wearable_rows_change_no_trust_score_on_postgres(pg_db, signal):
    signal(False)
    with pg_db.sync.begin() as conn:
        with_device, without = _seed(conn), _seed(conn, wearable=False)
    a = pg_db.run(ts.compute_trust_score(with_device, "metformin"))
    b = pg_db.run(ts.compute_trust_score(without, "metformin"))
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    assert not any(k.startswith("device_") for k in a["components"])


@pytest.mark.postgres
def test_on_counts_yes_days_in_90_days_for_this_medication_on_postgres(pg_db, signal):
    with pg_db.sync.begin() as conn:
        with_device, without = _seed(conn), _seed(conn, wearable=False)
    signal(False)
    off = pg_db.run(ts.compute_trust_score(with_device, "metformin"))
    signal(True)
    on = pg_db.run(ts.compute_trust_score(with_device, "metformin"))
    # Yes days 0 to 19 are covered (the No days and day 100 are not counted); days 0 to 15 are active
    assert {k: on["components"][k] for k in ("device_yes_days_covered", "device_yes_days_active", "device_bonus")} \
        == {"device_yes_days_covered": 20, "device_yes_days_active": 16, "device_bonus": 0.04}
    assert 0 < on["score"] - off["score"] <= 0.05 + 1e-9
    no_device = pg_db.run(ts.compute_trust_score(without, "metformin"))
    assert no_device["components"]["device_yes_days_covered"] == 0 and no_device["components"]["device_bonus"] == 0
    assert no_device["score"] == off["score"]
