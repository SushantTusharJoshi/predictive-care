"""Claim reliability: the owner's six goals as named scenarios, replay equals incremental, a property check, and the
real queries on Postgres. Synthetic data only."""
import json
import random
import uuid
from datetime import date, timedelta
from unittest.mock import AsyncMock

import pytest

from app.services import visibility as vis
from app.services.claim_reliability import (
    HALF_LIFE_DAYS,
    MIN_EVIDENCE,
    apply_event,
    can_apply,
    new_state,
    replay,
    sort_events,
    summarize,
)
from tests.conftest import auth_header

MED = "lisinopril"
START = date(2024, 1, 1)


def d(n: int) -> str:
    return (START + timedelta(days=n)).isoformat()


def refill(day: int, supply: int = 30, med: str = MED) -> dict:
    return {"kind": "refill", "date": d(day), "med": med, "supply_days": supply}


def claims(first: int, days: int, taken: bool = True, med: str = MED) -> list[dict]:
    return [{"kind": "claim", "date": d(first + i), "med": med, "taken": taken} for i in range(days)]


def er(day: int, complaint: str = "chest_pain") -> dict:
    return {"kind": "er", "date": d(day), "complaint": complaint}


def honest_months(months: int, start: int = 0, taken_days: int = 27) -> list[dict]:
    """Monthly 30-day refills with doses claimed on fewer days than the supply: claims and refills agree."""
    out = []
    for k in range(months + 1):
        out.append(refill(start + 30 * k))
        if k < months:
            out += claims(start + 30 * k, taken_days)
            out += claims(start + 30 * k + taken_days, 30 - taken_days, taken=False)
    return out


# ---------- the six goals ----------

def test_goal1_a_claim_is_counted():
    s = apply_event(new_state(), {"kind": "claim", "date": d(0), "med": MED, "taken": True})
    assert s["n_claims"] == 1 and summarize(s)["claimed_adherence_pct"] == 100.0


def test_goal1_respond_updates_reliability_in_the_same_request(client, monkeypatch, physician_token):
    import app.main as m
    monkeypatch.setattr(m, "record_patient_response", AsyncMock(return_value={"status": "recorded", "taken": True}))
    monkeypatch.setattr(m, "log_audit", AsyncMock())
    resp = client.post("/patients/00000000-0000-0000-0000-000000000001/respond", headers=auth_header(physician_token),
                       json={"medication_name": MED, "response": "YES"})
    assert resp.status_code == 200
    pid, ev = m.record_claim_event.await_args.args
    assert ev == {"kind": "claim", "date": date.today().isoformat(), "med": MED, "taken": True}
    assert "reliability" not in json.dumps(resp.json())   # the patient never sees a score


def test_goal1_snooze_is_not_a_claim(client, monkeypatch, physician_token):
    import app.main as m
    monkeypatch.setattr(m, "record_patient_response", AsyncMock(return_value={"status": "recorded"}))
    monkeypatch.setattr(m, "log_audit", AsyncMock())
    client.post("/patients/00000000-0000-0000-0000-000000000001/respond", headers=auth_header(physician_token),
                json={"medication_name": MED, "response": "SNOOZE"})
    m.record_claim_event.assert_not_awaited()


def test_goal2_only_physician_and_nurse_see_the_reliability():
    record = {"patient_id": "p", "mrn": "PC-1", "adherence_summary": [], "claim_reliability": {"label": "mixed"}}
    seen = {role for role in vis.ROLE_POLICY if "claim_reliability" in vis.redact_record(record, role)}
    assert seen == {"physician", "nurse"}
    assert "adherence_summary" in vis.redact_record(record, "patient")   # own taken/missed doses stay visible


def test_goal4_er_visit_after_claimed_doses_lowers_reliability():
    history = honest_months(12)
    before = summarize(replay(history))
    after = summarize(replay(history + claims(360, 15) + [er(375)]))
    assert after["reliability"] < before["reliability"]
    assert after["checks_contradicted"] == before["checks_contradicted"] + 1
    assert after["er_reason"].startswith(f"ER visit on {d(375)} (chest pain) after {MED}")
    # an ER visit for a complaint the medicine does not treat changes nothing
    unrelated = summarize(replay(history + claims(360, 15) + [er(375, "vaccination")]))
    assert unrelated["checks_contradicted"] == before["checks_contradicted"] and unrelated["er_reason"] is None


def test_goal4_er_visit_without_claims_is_not_held_against_the_patient():
    history = honest_months(12) + claims(360, 10, taken=False) + [er(370)]
    assert summarize(replay(history))["er_reason"] is None


def test_goal5_long_consistent_claims_earn_more_weight():
    short, long = summarize(replay(honest_months(3))), summarize(replay(honest_months(24)))
    assert short["label"] == "not_enough_data"
    assert long["label"] == "consistent" and not long["not_enough_data"]
    assert long["claim_weight"] > short["claim_weight"]
    assert long["interval_width"] < short["interval_width"]
    # the effective number sits closer to the claims than to the refills once the claims have earned it
    c, r, e = long["claimed_adherence_pct"], long["refill_adherence_pct"], long["effective_adherence_pct"]
    assert abs(e - c) <= abs(e - r) or c == r


def test_goal6_false_true_false_lands_mixed_not_pinned():
    events = [refill(0)] + claims(0, 40)                    # 40 days claimed on a 30-day supply: false
    events += [refill(40)] + claims(40, 25) + [refill(70)]  # 25 days claimed, refilled on time: true
    events += claims(70, 12) + [er(82), refill(100)]        # doses claimed, then an ER visit: false
    s = summarize(replay(events))
    assert (s["checks_confirmed"], s["checks_contradicted"]) == (1, 2)
    assert s["label"] == "mixed" and s["mixed"]
    assert 0.25 < s["reliability"] < 0.75
    assert s["interval"][0] < 0.5 < s["interval"][1]
    # and true-false-true is mixed too, on the other side of the middle
    tft = [refill(0)] + claims(0, 25) + [refill(30)] + claims(30, 40) + [refill(70)] + claims(70, 25) + [refill(100)]
    tft += claims(100, 25) + [refill(130)]
    t = summarize(replay(tft))
    assert t["label"] == "mixed" and t["reliability"] > s["reliability"]


def test_sparse_patient_says_what_is_missing():
    no_refills = summarize(replay(claims(0, 20)))
    assert no_refills["label"] == "not_enough_data" and no_refills["effective_adherence_pct"] is None
    assert any("No pharmacy refills" in m for m in no_refills["missing"])
    other_med = summarize(replay(claims(0, 20) + [refill(0, med="metformin"), refill(30, med="metformin")]))
    assert any("different medicines" in m for m in other_med["missing"])
    one_check = summarize(replay(honest_months(1)))
    assert one_check["checks"] == 1 and any(f"1 of the {MIN_EVIDENCE} checks" in m for m in one_check["missing"])
    empty = summarize(new_state())
    assert empty["reliability"] == 0.5 and empty["label"] == "not_enough_data"


def test_rich_history_decays_old_evidence():
    """Two years of honest claims followed by a year of contradictions: the recent year wins."""
    events = honest_months(24)
    for k in range(12):
        events += [refill(720 + 30 * k)] + claims(720 + 30 * k, 30) + [er(720 + 30 * k + 20)]
    s = summarize(replay(events))
    assert s["reliability"] < 0.5, s
    assert HALF_LIFE_DAYS > 0


# ---------- one code path: replay equals incremental ----------

def random_history(rng: random.Random, n_days: int = 400) -> list[dict]:
    meds = rng.sample(["lisinopril", "albuterol", "metformin"], rng.randint(1, 3))
    events = []
    for med in meds:
        supply, day = rng.choice([30, 60, 90]), rng.randint(0, 20)
        while day < n_days:
            events.append(refill(day, supply, med))
            day += supply + rng.randint(-3, 15)
        for day in range(0, n_days, rng.choice([1, 2, 3])):
            events.append({"kind": "claim", "date": d(day), "med": med, "taken": rng.random() < 0.85})
    events += [er(rng.randint(0, n_days), rng.choice(["chest_pain", "shortness_of_breath", "follow_up"]))
               for _ in range(rng.randint(0, 6))]
    return events


def test_replay_equals_incremental():
    rng = random.Random(7)
    for _ in range(30):
        events = sort_events(random_history(rng))
        split = rng.randint(0, len(events))
        state = replay(events[:split])
        for ev in events[split:]:
            assert can_apply(state, ev)
            state = json.loads(json.dumps(apply_event(state, ev)))   # through storage, as the API does
        assert state == replay(events)


def test_backdated_event_is_refused_incrementally():
    state = replay(claims(0, 10))
    assert not can_apply(state, refill(5))
    assert can_apply(state, refill(9)) is False   # same day as the last claim but sorts before it
    assert can_apply(state, refill(10))


def test_property_reliability_in_range_and_moves_toward_evidence():
    rng = random.Random(11)
    for _ in range(40):
        events = sort_events(random_history(rng, n_days=rng.randint(30, 900)))
        state = new_state()
        for ev in events:
            prev = summarize(state)["reliability"]
            nxt_state = apply_event(state, ev)
            nxt = summarize(nxt_state)
            assert 0.0 <= nxt["reliability"] <= 1.0
            lo, hi = nxt["interval"]
            assert 0.0 <= lo <= nxt["reliability"] <= hi <= 1.0
            gained_for = nxt_state["n_for"] > state["n_for"]
            gained_against = nxt_state["n_against"] > state["n_against"]
            if gained_for and not gained_against:
                assert nxt["reliability"] >= prev - 1e-9 or prev > 0.5   # toward 1, decay aside
            if gained_against and not gained_for:
                assert nxt["reliability"] <= prev + 1e-9 or prev < 0.5   # toward 0, decay aside
            state = nxt_state


# ---------- the real queries ----------

@pytest.mark.postgres
def test_backfill_and_live_update_on_postgres(pg_db):
    """Seeds synthetic rows, backfills, then records a new claim live: the saved state equals a full replay."""
    from sqlalchemy import text

    from app.data.backfill_claim_reliability import backfill
    from app.services import claim_reliability as cr

    pid = uuid.uuid4()
    today = date.today()
    with pg_db.sync.begin() as conn:
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, age) "
                          "VALUES (:p, 'Synthetic', 'Claims', 60)"), {"p": pid})
        for k in range(10):
            conn.execute(text("INSERT INTO pharmacy_refills (refill_id, patient_id, medication_name, refill_date, "
                              "supply_days) VALUES (gen_random_uuid(), :p, :m, :d, 30)"),
                         {"p": pid, "m": MED, "d": today - timedelta(days=300 - 30 * k)})
        for i in range(0, 300, 2):
            conn.execute(text("INSERT INTO adherence_events (event_id, patient_id, medication_name, event_date, taken, "
                              "patient_response) VALUES (gen_random_uuid(), :p, :m, :d, true, 'YES')"),
                         {"p": pid, "m": MED, "d": today - timedelta(days=300 - i)})
        conn.execute(text("INSERT INTO adherence_events (event_id, patient_id, medication_name, event_date, taken, "
                          "patient_response) VALUES (gen_random_uuid(), :p, :m, :d, false, 'SNOOZE')"),
                     {"p": pid, "m": MED, "d": today - timedelta(days=3)})
        conn.execute(text("INSERT INTO encounters (encounter_id, patient_id, encounter_date, encounter_type, "
                          "chief_complaint) VALUES (gen_random_uuid(), :p, :d, 'er', 'chest_pain')"),
                     {"p": pid, "d": today - timedelta(days=5)})

    first = pg_db.run(backfill())
    again = pg_db.run(backfill())
    assert first == again and sum(first.values()) == 1          # idempotent
    with pg_db.sync.begin() as conn:
        saved = conn.execute(text("SELECT state FROM claim_reliability_state WHERE patient_id = :p"), {"p": pid}).scalar()
        conn.execute(text("INSERT INTO adherence_events (event_id, patient_id, medication_name, event_date, taken, "
                          "patient_response) VALUES (gen_random_uuid(), :p, :m, :d, true, 'YES')"),
                     {"p": pid, "m": MED, "d": today})
    assert saved["n_claims"] == 150 and saved["last_er"]["complaint"] == "chest_pain"   # SNOOZE is not a claim

    live = pg_db.run(cr.record_event(str(pid), {"kind": "claim", "date": today.isoformat(), "med": MED, "taken": True}))
    assert live == pg_db.run(cr.rebuild(str(pid)))
    summary = pg_db.run(cr.get_claim_reliability(str(pid)))
    assert summary["er_reason"] and summary["checks_contradicted"] >= 1 and 0 <= summary["reliability"] <= 1
