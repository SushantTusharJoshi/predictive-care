"""Training/serving parity and leakage for all 33 servable inputs, on a real Postgres (opt-in, as the other
postgres tests).

Parity: for the same patients and date, every serving input equals the training input: the live 17 from
load_postgres, the 16 candidates from load_history, load_appointments and load_trends (the loaders the candidate
experiments train with). Serving here is both paths: one patient (database_pg.get_patient_feature_status, as the API
scores a patient) and the population (drift.load_live, which the nightly batch scorer and the drift check read), with
the candidate inputs on, as they are whenever a served model reads one.
Leakage: rows dated on or after the scoring date change no serving input.

There is no SQLite serving path (the old SQLite trainer is gone; serving reads Postgres only), so Postgres is the
only database tested.
"""
import asyncio
import uuid
from datetime import date, timedelta

import pandas as pd
import pytest
from sqlalchemy import text

import app.data.database_pg as db
from app.ml import train as tr

pytestmark = pytest.mark.postgres


@pytest.fixture()
def simulated(cohort_db):
    """60 generated patients whose data ends 40 days ago, then the simulated clinic through yesterday, which writes
    appointment_history (attended and missed visits) as well as encounters, vitals and doses."""
    from app.sim import clinic
    from tests.test_sim_labels_pg import _generate

    _generate(60, date.today() - timedelta(days=40))
    clinic.advance(cohort_db)
    # the simulator's missed visits are random (sometimes only one); two more each for five patients, before the
    # latest encounter, so missed_appts_90d is never all zero at the serving date
    with cohort_db.begin() as conn:
        latest = conn.execute(text(db._DATA_AS_OF_SQL)).scalar()
        for pid in conn.execute(text("SELECT patient_id FROM patients ORDER BY patient_id LIMIT 5")).scalars():
            for days in (3, 40):
                conn.execute(text("INSERT INTO appointment_history (appointment_id, patient_id, appointment_date, "
                                  "visit_type, status) VALUES (gen_random_uuid(), :p, :d, 'office_visit', 'missed')"),
                             {"p": pid, "d": latest - timedelta(days=days)})
    return cohort_db


def _training_inputs(engine, idx) -> pd.DataFrame:
    """All 33 inputs as training builds them at index date idx, one row per patient_id."""
    df, info = tr.load_postgres(engine, as_of=idx + timedelta(days=90))
    assert info["index_date"] == str(idx)
    for load in (tr.load_history, tr.load_appointments, tr.load_trends):
        df = df.merge(load(df["patient_id"], idx, engine), left_on="patient_id", right_index=True, how="left")
    return df.set_index("patient_id")[tr.SERVING_INPUT_COLS].astype(float)


def _served(pid: str, idx: date | None = None) -> dict | None:
    feats, _ = asyncio.run(db.get_patient_feature_status(pid, idx, candidates=True))
    return feats


def _assert_same(served: dict, trained: pd.Series, who: str):
    for col in tr.SERVING_INPUT_COLS:
        assert served[col] == pytest.approx(float(trained[col]), abs=1e-9), f"{who}: {col}"


@pytest.mark.parametrize("when", ["training index date", "serving date"])
def test_every_serving_input_equals_the_training_input(simulated, when):
    """Training's index date (latest encounter - 90 days, load_postgres) and the serving date (the day after the
    latest encounter, where the simulated clinic's recent rows fall inside every window)."""
    with simulated.connect() as conn:
        latest = conn.execute(text(db._DATA_AS_OF_SQL)).scalar()
    idx = latest - timedelta(days=90) if when == "training index date" else db.serving_index_date(latest)
    trained = _training_inputs(simulated, idx)
    assert len(trained) >= 40
    if when == "serving date":
        # the candidate inputs are not all defaults here, so the comparison means something
        assert (trained["missed_appts_90d"] > 0).any() and (trained["prior_acute_12m"] > 0).any()
        assert (trained["hba1c_slope"] != 0).any() and trained["sbp_30d"].nunique() > 1
    compared = 0
    for pid, row in trained.iterrows():
        served = _served(pid, idx)
        if served is None:   # app.ml.sufficiency: not enough data before this date to score
            continue
        _assert_same(served, row, pid)
        compared += 1
    assert compared >= 30


def test_population_path_equals_one_patient_serving_at_the_live_date(simulated):
    """drift.load_live (nightly batch scorer, drift check, alerts) and the per-patient path give the same 33 inputs at
    the serving date (the day after the data's latest encounter)."""
    from app.ml import drift

    live = drift.load_live(simulated, candidates=True).set_index("patient_id")
    assert set(tr.SERVING_INPUT_COLS) <= set(live.columns)
    with simulated.connect() as conn:
        latest = conn.execute(text(db._DATA_AS_OF_SQL)).scalar()
    trained = _training_inputs(simulated, db.serving_index_date(latest))
    compared = 0
    for pid, row in live.head(25).iterrows():
        _assert_same(row.to_dict(), trained.loc[pid], f"load_live {pid}")
        served = _served(pid)                          # default index: serving_index_date(latest)
        if served is not None:
            _assert_same(served, row, f"one patient {pid}")
            compared += 1
    assert compared >= 15


def _add_rows_on_and_after(engine, pid: str, idx: date):
    """Every kind of row a candidate or live input reads, dated on the scoring date and after it."""
    with engine.begin() as conn:
        for k in (0, 1, 10, 45, 120):
            day = idx + timedelta(days=k)
            for kind, why in (("er", "shortness_of_breath"), ("surgery", "post-op"), ("inpatient", "chest_pain"),
                              ("office_visit", "lab_review")):
                conn.execute(text("INSERT INTO encounters (encounter_id, patient_id, encounter_date, encounter_type, "
                                  "chief_complaint) VALUES (gen_random_uuid(), :p, :d, :t, :c)"),
                             {"p": pid, "d": day, "t": kind, "c": why})
            for test_name, value in (("hba1c", 14.0 + k), ("creatinine", 6.0 + k)):
                conn.execute(text("INSERT INTO lab_results (lab_id, patient_id, test_name, value, lab_date) "
                                  "VALUES (gen_random_uuid(), :p, :t, :v, :d)"),
                             {"p": pid, "t": test_name, "v": value, "d": day})
            conn.execute(text("INSERT INTO vitals (vital_id, patient_id, vital_date, systolic_bp, heart_rate) "
                              "VALUES (gen_random_uuid(), :p, :d, 240, 190)"), {"p": pid, "d": day})
            conn.execute(text("INSERT INTO appointment_history (appointment_id, patient_id, appointment_date, "
                              "visit_type, status) VALUES (gen_random_uuid(), :p, :d, 'office_visit', 'missed')"),
                         {"p": pid, "d": day})
            for condition in ("heart_failure", "ckd", "copd"):
                conn.execute(text("INSERT INTO diagnoses (diagnosis_id, patient_id, condition, onset_date) "
                                  "VALUES (gen_random_uuid(), :p, :c, :d)"), {"p": pid, "c": condition, "d": day})


def test_serving_ignores_rows_on_or_after_the_scoring_date(simulated, monkeypatch):
    from app.ml import drift

    with simulated.connect() as conn:
        latest = conn.execute(text(db._DATA_AS_OF_SQL)).scalar()
    idx = db.serving_index_date(latest)
    # the population path anchors on the latest encounter, which the added rows would move: pin it to this date
    monkeypatch.setattr(db, "_DATA_AS_OF_SQL", f"SELECT CAST('{latest}' AS date)")
    trained = _training_inputs(simulated, idx)
    pids = [p for p in trained.index if _served(p, idx) is not None][:3]
    assert pids
    before = {p: _served(p, idx) for p in pids}
    before_pop = trained.loc[pids]
    before_live = drift.load_live(simulated, candidates=True).set_index("patient_id").loc[pids, tr.SERVING_INPUT_COLS]
    for p in pids:
        _add_rows_on_and_after(simulated, p, idx)
    for p in pids:
        after = _served(p, idx)
        assert {c: after[c] for c in tr.SERVING_INPUT_COLS} == {c: before[p][c] for c in tr.SERVING_INPUT_COLS}, p
    pd.testing.assert_frame_equal(_training_inputs(simulated, idx).loc[pids], before_pop)
    after_live = drift.load_live(simulated, candidates=True).set_index("patient_id").loc[pids, tr.SERVING_INPUT_COLS]
    pd.testing.assert_frame_equal(after_live, before_live)
    # the added rows are real inputs: scored on a later date they do change the inputs (the check can fail)
    later = _served(pids[0], idx + timedelta(days=200))
    assert later["days_since_surgery"] <= 80 and later["missed_appts_90d"] >= 1   # surgery at idx + 120


def test_a_patient_with_no_rows_of_any_kind_gets_the_training_defaults(simulated):
    """One-patient serving of someone with no encounters, diagnoses, labs, vitals or appointments before the date."""
    pid = str(uuid.uuid4())
    with simulated.begin() as conn:
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, mrn, age) "
                          "VALUES (:p, 'F', 'L', 'T-EMPTY', 50)"), {"p": pid})
    got = asyncio.run(_candidates_only(pid, date(2026, 1, 1)))
    trained = pd.concat([tr.load_history([pid], date(2026, 1, 1), simulated),
                         tr.load_appointments([pid], date(2026, 1, 1), simulated),
                         tr.load_trends([pid], date(2026, 1, 1), simulated)], axis=1).loc[pid]
    for col in tr.CANDIDATE_INPUT_COLS:
        assert got[col] == float(trained[col]), col


async def _candidates_only(pid: str, idx: date) -> dict:
    async with db.get_session() as session:
        return await db.candidate_inputs_for(session, pid, idx)


def test_a_served_model_on_all_33_inputs_is_scored_by_the_batch_path(simulated, monkeypatch):
    """apply_bundle with a model that reads all 33 turns the candidate inputs on: the nightly batch path
    (main._population_scores over drift.load_live) hands the model every input, and nothing is refused."""
    import numpy as np

    import app.main as m
    from tests.test_unservable_inputs import RecordingModel

    class Needs33(RecordingModel):
        def predict_proba(self, X):
            assert list(X.columns) == tr.SERVING_INPUT_COLS and not X.isna().any().any()
            return super().predict_proba(X)

    saved = (dict(m.MODELS), list(m.FEATURE_COLS), dict(m.UNSERVABLE_INPUTS), db.candidate_inputs_served())
    try:
        model = Needs33(tr.SERVING_INPUT_COLS)
        m.apply_bundle({"models": {"care_need_90d": {"model": model}}, "feature_cols": tr.SERVING_INPUT_COLS}, {},
                       {"version": "v33", "sha256": "x"})
        assert m.UNSERVABLE_INPUTS == {} and db.candidate_inputs_served()
        scores = m._population_scores(every_patient=True)
        assert len(scores) >= 40 and model.calls == 1
        assert all(np.isclose(s["care_need_90d"], 0.3) for s in scores.values())
    finally:
        m.MODELS.clear()
        m.MODELS.update(saved[0])
        m.FEATURE_COLS[:] = saved[1]
        m.UNSERVABLE_INPUTS.clear()
        m.UNSERVABLE_INPUTS.update(saved[2])
        db.serve_candidate_inputs(saved[3])
