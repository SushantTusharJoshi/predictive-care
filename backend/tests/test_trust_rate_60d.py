"""FR-3.2.3: the trust score reads the 30, 60 and 90-day adherence rates, with documented weights."""
import asyncio
import uuid
from contextlib import asynccontextmanager
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.services import trust_score as ts


def test_weights_add_up_to_one_and_keep_the_old_rate_share():
    w = ts.WEIGHTS
    assert sum(w.values()) == pytest.approx(1.0)
    # the 60-day rate took its weight from the 90-day rate (0.40 before), so the rate share stays 0.55
    assert w["rate_90d"] + w["rate_60d"] + w["rate_30d"] == pytest.approx(0.55)
    assert (w["response_pattern"], w["refill_alignment"], w["rate_30d"]) == (0.20, 0.25, 0.15)


def test_equal_rates_give_the_old_score():
    old = 0.40 * 0.8 + 0.20 * 0.5 + 0.25 * 0.9 + 0.15 * 0.8
    assert ts.composite_score(0.8, 0.8, 0.8, 0.5, 0.9) == pytest.approx(old)


def test_the_60_day_rate_moves_the_score_by_its_weight():
    base = ts.composite_score(0.6, 0.6, 0.6, 0.5, 1.0)
    assert ts.composite_score(0.6, 1.0, 0.6, 0.5, 1.0) - base == pytest.approx(0.15 * 0.4)
    # the most it can move against the old formula is 0.15 (60-day rate 1.0 vs 90-day 0.0 or the reverse)
    old = lambda r90, r30: 0.40 * r90 + 0.20 * 0.5 + 0.25 * 1.0 + 0.15 * r30  # noqa: E731
    assert abs(ts.composite_score(0.0, 1.0, 0.0, 0.5, 1.0) - old(0.0, 0.0)) == pytest.approx(0.15)


def test_penalty_and_clipping():
    assert ts.composite_score(1, 1, 1, 1, 1, penalty=0.15) == pytest.approx(0.85)
    assert ts.composite_score(0, 0, 0, 0, 0, penalty=0.15) == 0.0


class _Session:
    def __init__(self, row):
        self.row, self.calls, self.added = row, 0, []

    async def execute(self, *_a, **_k):
        self.calls += 1
        if self.calls == 1:
            return SimpleNamespace(first=lambda: self.row)
        return iter([(True,), (False,)])

    def add(self, obj):
        self.added.append(obj)


def test_compute_reports_rate_60d_and_uses_it(monkeypatch):
    row = SimpleNamespace(rate_30d=1.0, rate_60d=0.5, rate_90d=0.7, avg_latency=15, latency_stddev=5,
                          total_events=90, refill_ratio=1.0, refill_count=3)
    session = _Session(row)

    @asynccontextmanager
    async def fake_session():
        yield session

    monkeypatch.setattr(ts, "get_session", fake_session)
    out = asyncio.run(ts.compute_trust_score("00000000-0000-0000-0000-000000000001", "metformin"))
    assert out["components"]["rate_60d"] == 0.5
    expected = 0.25 * 0.7 + 0.15 * 0.5 + 0.15 * 1.0 + 0.20 * 0.5 + 0.25 * 1.0
    assert out["score"] == round(expected, 3)
    assert session.added[0].components["rate_60d"] == 0.5


@pytest.mark.postgres
def test_rates_over_30_60_and_90_days_on_postgres(pg_db):
    from sqlalchemy import text
    pid = uuid.uuid4()
    with pg_db.sync.begin() as conn:
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, age) VALUES (:p, 'A', 'B', 70)"),
                     {"p": pid})
        # days 0 to 29 taken, 30 to 59 missed, 60 to 89 taken. The windows include their first day (event_date >=
        # CURRENT_DATE - N), so 30-day = 30/31, 60-day = 31/61 and 90-day = 60/90
        for d in range(90):
            conn.execute(text("INSERT INTO adherence_events (event_id, patient_id, medication_name, event_date, taken) "
                              "VALUES (:e, :p, 'metformin', :d, :t)"),
                         {"e": uuid.uuid4(), "p": pid, "d": date.today() - timedelta(days=d), "t": not 30 <= d < 60})
    c = pg_db.run(ts.compute_trust_score(str(pid), "metformin"))["components"]
    assert c["rate_30d"] == round(30 / 31, 3)
    assert c["rate_60d"] == round(31 / 61, 3)
    assert c["historical_rate_90d"] == round(60 / 90, 3)
