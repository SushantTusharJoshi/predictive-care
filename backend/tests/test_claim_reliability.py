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


def dx(condition: str, day: int = 0) -> dict:
    return {"kind": "diagnosis", "date": d(day), "condition": condition}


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
    history = honest_months(12) + [dx("Coronary artery disease")]
    before = summarize(replay(history))
    after = summarize(replay(history + claims(360, 15) + [er(375, "Chest pain")]))
    assert after["reliability"] < before["reliability"]
    assert after["checks_contradicted"] == before["checks_contradicted"] + 1
    assert after["er_reason"] == (
        "On January 10, 2025 the patient went to the ER with chest pain. They have coronary artery disease, which "
        "lisinopril treats, and had answered \"Taken\" to 14 of 14 lisinopril reminders in the 14 days before.")
    # unrelated visits (injury, infection, vaccination) never count
    for reason in ("vaccination", "Fall with wrist fracture", "Urinary tract infection"):
        unrelated = summarize(replay(history + claims(360, 15) + [er(375, reason)]))
        assert unrelated["checks_contradicted"] == before["checks_contradicted"] and unrelated["er_reason"] is None


def test_goal4_er_counts_only_for_the_patients_own_condition_and_partial_links_count_half():
    base = honest_months(12) + claims(360, 15)
    no_condition = summarize(replay(base + [er(375)]))
    assert no_condition["er_reason"] is None   # chest pain, but no heart condition on record
    partial = summarize(replay(base + [dx("hypertension"), dx("diabetes_type2"), er(375)]))
    direct = summarize(replay(base + [dx("coronary_artery_disease"), er(375)]))
    assert partial["checks_contradicted"] == 0.5 and direct["checks_contradicted"] == 1.0
    assert "high blood pressure" in partial["er_reason"] and "half weight" in partial["er_reason"]
    assert partial["reliability"] > direct["reliability"]
    # a condition diagnosed after the visit does not explain it
    later = summarize(replay(base + [dx("coronary_artery_disease", 400), er(375)]))
    assert later["er_reason"] is None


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
    events += claims(70, 12) + [dx("heart failure"), er(82), refill(100)]   # doses claimed, then an ER visit: false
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
    events = honest_months(24) + [dx("coronary_artery_disease")]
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
    events += [dx(rng.choice(["hypertension", "asthma", "coronary_artery_disease", "heart_failure"]),
                  rng.randint(0, n_days)) for _ in range(rng.randint(0, 3))]
    events += [{"kind": "medication", "date": d(rng.randint(0, n_days)), "med": rng.choice(["Losartan Potassium 50 MG"])}
               for _ in range(rng.randint(0, 1))]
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
        conn.execute(text("INSERT INTO diagnoses (diagnosis_id, patient_id, condition, onset_date) "
                          "VALUES (gen_random_uuid(), :p, 'Coronary artery disease', :d)"),
                     {"p": pid, "d": today - timedelta(days=400)})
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
    assert saved["n_claims"] == 150 and saved["last_er"]["reason"] == "chest_pain"   # SNOOZE is not a claim

    live = pg_db.run(cr.record_event(str(pid), {"kind": "claim", "date": today.isoformat(), "med": MED, "taken": True}))
    assert live == pg_db.run(cr.rebuild(str(pid)))
    summary = pg_db.run(cr.get_claim_reliability(str(pid)))
    assert summary["er_reason"] and summary["checks_contradicted"] >= 1 and 0 <= summary["reliability"] <= 1


# ---------- medicine identity and holistic evidence (owner decisions 1 and 3) ----------

def test_every_catalogue_medicine_has_a_sourced_indication():
    from app.data.prescriptions.spec import load_catalogue
    from app.services.med_knowledge import INDICATIONS
    for name in load_catalogue()["MED_NAMES"]:
        drug_class, conditions, source = INDICATIONS[name]
        assert drug_class and conditions and source, name


@pytest.mark.parametrize("raw,key", [("Metformin", "metformin"), ("metformin hydrochloride 500 MG Oral Tablet", "metformin"),
                                     ("Glucophage XR 750mg", "metformin"), ("Losartan Potassium 50 MG", "losartan"),
                                     ("amlodipine besylate", "amlodipine"), ("ProAir HFA 90 mcg/actuation", "albuterol"),
                                     ("Zoloft", "sertraline"), ("Unknown Drug 5 mg", "unknown drug")])
def test_medicine_names_normalize_to_one_ingredient(raw, key):
    from app.services.med_knowledge import normalize_med
    assert normalize_med(raw) == key


def test_brand_and_generic_names_are_matched_before_checking():
    events = [refill(0, med="Zestril 10 mg"), refill(30, med="Zestril 10 mg")] + claims(0, 27, med="lisinopril")
    assert summarize(replay(events))["checks_confirmed"] == 1.0


def same_condition_history(on_time: bool) -> list[dict]:
    """Lisinopril answered but never refilled; losartan (also for high blood pressure) refilled."""
    gap = 30 if on_time else 50
    events = []
    for k in range(4):
        events.append(refill(gap * k, med="losartan"))
        events += claims(gap * k, gap, med=MED)
    return events + [refill(gap * 4, med="losartan")]


def test_partial_evidence_from_another_medicine_for_the_same_condition():
    on_time = summarize(replay(same_condition_history(True)))
    assert on_time["checks_confirmed"] == 2.0 and on_time["checks_partial"] == 4   # four refills at half weight
    lapse = summarize(replay(same_condition_history(False)))
    assert lapse["checks_contradicted"] == 2.0 and lapse["reliability"] < 0.5
    # without the partial rule there is nothing to check at all
    assert summarize(replay(same_condition_history(True), partial=False))["checks"] == 0


def test_unrelated_pharmacy_activity_is_not_evidence():
    events = []
    for k in range(5):
        events += [refill(30 * k, med="sertraline")] + claims(30 * k, 30, med=MED)
    s = summarize(replay(events))
    assert s["checks"] == 0 and s["label"] == "not_enough_data"
    assert any("not even a partial check" in m for m in s["missing"])


# ---------- the new event routes change the score in the same request ----------

@pytest.mark.postgres
def test_recorded_visit_and_refill_change_the_score_in_the_same_request(pg_db):
    from unittest.mock import patch

    from sqlalchemy import text
    from starlette.testclient import TestClient

    from app.main import app
    from app.services import claim_reliability as cr

    pid, today = uuid.uuid4(), date.today()
    with pg_db.sync.begin() as conn:
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, age) "
                          "VALUES (:p, 'Synthetic', 'Visit', 70)"), {"p": pid})
        conn.execute(text("INSERT INTO care_team (patient_id, staff_username, role) VALUES (:p, 'physician', 'physician')"),
                     {"p": pid})
        conn.execute(text("INSERT INTO diagnoses (diagnosis_id, patient_id, condition, onset_date) "
                          "VALUES (gen_random_uuid(), :p, 'heart_failure', :d)"), {"p": pid, "d": today - timedelta(days=90)})
        for k in range(14):
            conn.execute(text("INSERT INTO adherence_events (event_id, patient_id, medication_name, event_date, taken, "
                              "patient_response) VALUES (gen_random_uuid(), :p, 'furosemide', :d, true, 'YES')"),
                         {"p": pid, "d": today - timedelta(days=15 - k)})
    pg_db.run(cr.rebuild(str(pid)))
    before = pg_db.run(cr.get_claim_reliability(str(pid)))

    def token(http, user):
        return {"Authorization": "Bearer " + http.post("/auth/login", json={"username": user, "password": user}).json()["token"]}

    with patch("app.main.init_db"), patch("app.main.close_db"), patch("app.main.load_models"), TestClient(app) as http:
        app.state.limiter.reset()
        resp = http.post(f"/patients/{pid}/encounters", headers=token(http, "physician"),
                         json={"encounter_date": (today - timedelta(days=1)).isoformat(), "encounter_type": "er",
                               "reason": "Shortness of breath"})
        assert resp.status_code == 201, resp.text
        after_visit = pg_db.run(cr.get_claim_reliability(str(pid)))
        resp = http.post(f"/patients/{pid}/refills", headers=token(http, "ph.chen"),
                         json={"medication_name": "Lasix 40 mg", "refill_date": today.isoformat(), "supply_days": 30})
        assert resp.status_code == 201, resp.text

    assert before["er_reason"] is None and after_visit["checks_contradicted"] == 1.0
    assert "heart failure, which furosemide treats" in after_visit["er_reason"]
    assert after_visit["reliability"] < before["reliability"]
    with pg_db.sync.begin() as conn:
        state = conn.execute(text("SELECT state FROM claim_reliability_state WHERE patient_id = :p"), {"p": pid}).scalar()
        audit = conn.execute(text("SELECT action, details FROM audit_log WHERE action IN ('record_refill', 'record_encounter')"
                                  " ORDER BY id")).all()
    assert state["n_refills"] == 1 and "furosemide" in state["refill_meds"]   # Lasix matched to its ingredient
    assert [a for a, _ in audit] == ["record_encounter", "record_refill"]
    assert all(set(d) == {"refill_id" if a == "record_refill" else "encounter_id", "status"} | ({"outcome"} & set(d))
               for a, d in audit)
