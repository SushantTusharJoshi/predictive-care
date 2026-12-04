"""Research seed (reliance): the admin's Reliance panel, GET /oversight/reliance (app.services.reliance).

Override rate with and without the explanation viewed, median decision seconds per group, follow rate when the model
was right and when it was wrong, "too few decisions" under MIN_DECISIONS, admin only, aggregates only.
"""
import json
from datetime import date, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text

import app.data.database_pg as db
from app.ml import drift
from app.ml import train as tr
from app.services import reliance as svc
from tests.conftest import auth_header, login

TH = {"er_visit_30d": 0.4, "care_need_30d": 0.4, "care_need_90d": 0.4}
DAY = date(2026, 1, 1)
LATEST = date(2026, 6, 1)   # every 30 and 90-day window from DAY has closed


def _dec(verb, viewed=None, seconds=None, rec="r0", action="decide_recommendation"):
    details = {"action": verb} if verb else {}
    if viewed is not None:
        details["rationale_viewed"] = viewed
    if seconds is not None:
        details["decision_seconds"] = seconds
    return {"action": action, "resource": rec, "details": details}


def test_the_rule_constants_match_the_training_labels():
    assert svc.WINDOW_DAYS == drift.LABEL_WINDOW_DAYS
    assert svc.OUTCOME_TYPES["er_visit_30d"] == ("er",)
    assert svc.OUTCOME_TYPES["care_need_30d"] == svc.OUTCOME_TYPES["care_need_90d"] == tr.ACUTE_TYPES


def test_override_rate_and_median_seconds_per_group():
    decisions = ([_dec("rejected", True, s) for s in range(1, 4)] + [_dec("approved", True, s) for s in range(4, 11)]
                 + [_dec("approved", False, 2.0) for _ in range(10)]
                 + [_dec(None, False, 8.0, action="override_prediction") for _ in range(5)]
                 + [_dec("modified")])
    out = svc.summarize(decisions, {}, {}, LATEST, TH)
    viewed, not_viewed, unknown = (out["groups"][g] for g in svc.GROUPS)
    assert (viewed["decisions"], viewed["overrides"], viewed["override_rate"], viewed["median_seconds"]) == \
        (10, 3, 0.3, 5.5)
    assert (not_viewed["decisions"], not_viewed["overrides"], not_viewed["override_rate"]) == (15, 5, 0.333)
    assert not_viewed["median_seconds"] == 2.0
    # one old-client decision: counted, but too few for a rate
    assert (unknown["decisions"], unknown["overrides"], unknown["override_rate"], unknown["median_seconds"]) == \
        (1, 1, None, None)
    assert out["total_decisions"] == 26


def test_too_few_decisions_show_no_number():
    out = svc.summarize([_dec("rejected", True, 3.0) for _ in range(svc.MIN_DECISIONS - 1)], {}, {}, LATEST, TH)
    g = out["groups"]["viewed"]
    assert g["decisions"] == 9 and g["override_rate"] is None and g["median_seconds"] is None
    assert out["by_model_correctness"]["model_right"]["follow_rate"] is None


@pytest.mark.parametrize("target,encounters,latest,want", [
    ("er_visit_30d", [(DAY + timedelta(days=5), "er")], LATEST, True),
    ("er_visit_30d", [(DAY + timedelta(days=5), "inpatient")], LATEST, False),      # not an ER visit
    ("care_need_30d", [(DAY + timedelta(days=5), "inpatient")], LATEST, True),
    ("care_need_30d", [(DAY + timedelta(days=30), "er")], LATEST, False),           # the window's end is excluded
    ("care_need_90d", [(DAY + timedelta(days=60), "urgent_care")], LATEST, True),
    ("er_visit_30d", [(DAY - timedelta(days=1), "er")], LATEST, False),             # before the recommendation
    ("er_visit_30d", [(DAY + timedelta(days=1), "office")], LATEST, False),
    ("er_visit_30d", [], DAY + timedelta(days=29), None),                           # window still open
    ("care_need_90d", [(DAY + timedelta(days=5), "er")], DAY + timedelta(days=60), None),
    ("er_visit_30d", [], None, None),
])
def test_the_outcome_rule(target, encounters, latest, want):
    rec = {"prediction_type": target, "created_at": datetime(2026, 1, 1, 15, 30)}
    assert svc.outcome_observed(rec, encounters, latest) is want


def test_follow_rate_when_the_model_was_right_and_when_it_was_wrong():
    # r_hit: flagged (0.8) and the patient had an ER visit: right. r_miss: flagged, no visit: wrong.
    recs = {"r_hit": {"patient_id": "p1", "prediction_type": "er_visit_30d", "predicted_probability": 0.8,
                      "created_at": DAY},
            "r_miss": {"patient_id": "p2", "prediction_type": "er_visit_30d", "predicted_probability": 0.8,
                       "created_at": DAY},
            "r_open": {"patient_id": "p1", "prediction_type": "care_need_90d", "predicted_probability": 0.1,
                       "created_at": LATEST - timedelta(days=10)}}
    enc = {"p1": [(DAY + timedelta(days=3), "er")]}
    decisions = ([_dec("approved", True, rec="r_hit") for _ in range(9)] + [_dec("rejected", True, rec="r_hit")]
                 + [_dec("approved", False, rec="r_miss") for _ in range(4)]
                 + [_dec("rejected", False, rec="r_miss") for _ in range(6)]
                 + [_dec("approved", rec="r_open"), _dec("approved", rec="gone"),
                    _dec(None, action="override_prediction", rec="p1")])
    out = svc.summarize(decisions, recs, enc, LATEST, TH)
    assert out["by_model_correctness"]["model_right"] == {"decisions": 10, "followed": 9, "follow_rate": 0.9}
    assert out["by_model_correctness"]["model_wrong"] == {"decisions": 10, "followed": 4, "follow_rate": 0.4}
    assert out["outcome_unknown"] == 2   # window still open, and a recommendation no longer in the table
    assert out["rules"]["min_decisions"] == svc.MIN_DECISIONS


def test_a_low_score_with_no_outcome_is_right_too():
    recs = {"r": {"patient_id": "p", "prediction_type": "care_need_30d", "predicted_probability": 0.05,
                  "created_at": DAY}}
    out = svc.summarize([_dec("approved", rec="r") for _ in range(10)], recs, {}, LATEST, TH)
    assert out["by_model_correctness"]["model_right"]["decisions"] == 10


# ---------- the route ----------

SENTINEL_PATIENT = "00000000-0000-0000-0000-00000000dead"


@pytest.fixture()
def fake_inputs(monkeypatch):
    rec_id = "00000000-0000-0000-0000-00000000beef"
    recs = {rec_id: {"patient_id": SENTINEL_PATIENT, "prediction_type": "er_visit_30d", "predicted_probability": 0.9,
                     "created_at": DAY}}
    decisions = [_dec("approved", True, 12.0, rec=rec_id) for _ in range(12)]
    monkeypatch.setattr(svc, "load_reliance_inputs", AsyncMock(
        return_value=(decisions, recs, {SENTINEL_PATIENT: [(DAY, "er")]}, LATEST)))
    monkeypatch.setattr(db, "log_audit", AsyncMock())


@pytest.mark.parametrize("username,status", [("admin", 200), ("physician", 403), ("nurse", 403),
                                             ("coordinator", 403), ("ph.chen", 403), ("patient1", 403)])
def test_admin_only(client, fake_inputs, username, status):
    token = login(client, username).json()["token"]
    resp = client.get("/oversight/reliance", headers=auth_header(token))
    assert resp.status_code == status


def test_the_admin_gets_aggregates_only(client, fake_inputs, admin_token):
    resp = client.get("/oversight/reliance", headers=auth_header(admin_token))
    assert resp.status_code == 200
    body = resp.json()
    assert body["groups"]["viewed"] == {"decisions": 12, "overrides": 0, "override_rate": 0.0,
                                        "timed_decisions": 12, "median_seconds": 12.0}
    assert body["by_model_correctness"]["model_right"]["follow_rate"] == 1.0
    raw = json.dumps(body)
    assert SENTINEL_PATIENT not in raw and "beef" not in raw and "PC-" not in raw
    assert db.log_audit.await_args.args[2] == "view_reliance"


# ---------- the real query ----------

@pytest.mark.postgres
def test_the_loader_on_postgres(pg_db):
    pid, rec = "00000000-0000-0000-0000-0000000000c1", "00000000-0000-0000-0000-0000000000d1"
    with pg_db.sync.begin() as conn:
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, mrn) VALUES (:p, 'F', 'L', 'PC-R1')"),
                     {"p": pid})
        conn.execute(text("INSERT INTO scheduling_recommendations (recommendation_id, patient_id, prediction_type, "
                          "predicted_probability, status, created_at) VALUES (:r, :p, 'er_visit_30d', 0.9, 'approved', "
                          ":c)"), {"r": rec, "p": pid, "c": datetime(2026, 1, 1, 9)})
        for d, t in ((date(2026, 1, 5), "er"), (date(2026, 1, 6), "office"), (date(2026, 3, 1), "office")):
            conn.execute(text("INSERT INTO encounters (encounter_id, patient_id, encounter_date, encounter_type) "
                              "VALUES (gen_random_uuid(), :p, :d, :t)"), {"p": pid, "d": d, "t": t})
    for _ in range(10):
        pg_db.run(db.log_audit("physician", "physician", "decide_recommendation", rec, patient_id=pid,
                               details={"outcome": "allowed", "action": "approved", "rationale_viewed": True,
                                        "decision_seconds": 30.0}))
    pg_db.run(db.log_audit("physician", "physician", "override_prediction", pid, patient_id=pid))
    pg_db.run(db.log_audit("physician", "physician", "view_patient", pid, patient_id=pid))   # not a decision

    decisions, recs, enc, latest = pg_db.run(svc.load_reliance_inputs())
    assert len(decisions) == 11 and latest == date(2026, 3, 1)
    assert recs[rec]["predicted_probability"] == 0.9
    assert enc[pid] == [(date(2026, 1, 5), "er")]   # outcome types only
    out = svc.summarize(decisions, recs, enc, latest, TH)
    assert out["groups"]["viewed"]["median_seconds"] == 30.0
    assert out["groups"]["not_recorded"]["overrides"] == 1
    assert out["by_model_correctness"]["model_right"] == {"decisions": 10, "followed": 10, "follow_rate": 1.0}
