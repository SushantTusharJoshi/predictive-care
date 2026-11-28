"""PC-F15: the yes-streak is a true consecutive run, reset on a miss."""
import re
import uuid
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.services.trust_score import (
    STREAK_PENALTY,
    STREAK_SUSPICIOUS,
    consecutive_yes_streak,
    streak_penalty,
)


class TestConsecutiveStreak:
    def test_29_yes_1_no_1_yes_is_not_a_30_day_streak(self):
        events = [True] * 29 + [False] + [True]
        assert consecutive_yes_streak(events) == 1
        assert streak_penalty(consecutive_yes_streak(events)) == 0.0

    def test_30_unbroken_yes_is_penalised(self):
        assert consecutive_yes_streak([True] * 30) == STREAK_SUSPICIOUS
        assert streak_penalty(STREAK_SUSPICIOUS) == STREAK_PENALTY

    def test_miss_at_the_end_resets(self):
        assert consecutive_yes_streak([True] * 40 + [False]) == 0

    def test_empty_history(self):
        assert consecutive_yes_streak([]) == 0


def test_no_bind_param_cast_shorthand():
    """`:pid::uuid` is not parsed as a bind parameter by SQLAlchemy text(); it broke
    the trust-score and reminder endpoints on Postgres. Use CAST(:pid AS uuid)."""
    app_dir = Path(__file__).resolve().parents[1] / "app"
    bad = [str(p) for p in app_dir.rglob("*.py") if re.search(r":\w+::\w+", p.read_text())]
    assert not bad, bad


@pytest.mark.postgres
def test_streak_on_postgres(pg_db):
    """Runs on the schema the API creates at startup (pg_db); it used to assume tables already existed."""
    from sqlalchemy import text

    from app.services.trust_score import compute_trust_score

    pid = uuid.uuid4()
    start = date.today() - timedelta(days=31)
    flags = [True] * 29 + [False] + [True]
    with pg_db.sync.begin() as conn:
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, age) "
                          "VALUES (:p, 'Streak', 'Test', 50)"), {"p": pid})
        for i, taken in enumerate(flags):
            conn.execute(text(
                "INSERT INTO adherence_events (event_id, patient_id, medication_name, event_date, taken) "
                "VALUES (:e, :p, 'testmed', :d, :t)"),
                {"e": uuid.uuid4(), "p": pid, "d": start + timedelta(days=i), "t": taken})

    result = pg_db.run(compute_trust_score(str(pid), "testmed"))
    assert result["components"]["yes_streak"] == 1
    assert result["components"]["streak_penalty"] == 0.0
