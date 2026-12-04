"""FR-3.1.5 next illness, top 3 (app/ml/next_conditions.py): labels and inputs around the index date (with a
leakage check that must fail for a builder reading past it), the top 3 skipping held groups, evidence in plain
words, the verified candidate file, and /predict with the setting off (unchanged) and on."""
from datetime import date
from unittest.mock import AsyncMock, patch

import numpy as np
import pandas as pd
import pytest

from app import main
from app.ml import next_conditions as nc
from tests.conftest import auth_header
from tests.test_visibility import MRN, P1, _token, world  # noqa: F401  (world is a fixture)

IDX = date(2025, 8, 21)


def _patients(n=3):
    return pd.DataFrame({"patient_id": [f"p{i}" for i in range(n)], "age": [70, 50, 30][:n],
                         "gender_m": [1, 0, 1][:n], "bmi": [31.0, 24.0, 22.0][:n], "smoker": [1, 0, 0][:n],
                         "n_sdoh_risks": [2, 0, 1][:n]})


def _dx(rows):
    return pd.DataFrame(rows, columns=["patient_id", "condition", "onset_date"])


BEFORE = [("p0", "hypertension", "2024-01-01"), ("p1", "asthma", None), ("p0", "not_a_group", "2023-01-01")]


def test_labels_count_only_first_onsets_inside_the_window():
    dx = _dx(BEFORE + [("p0", "ckd", "2025-08-21"),            # on the index date: new
                       ("p0", "hypertension", "2025-09-01"),   # held before: never new
                       ("p1", "copd", "2026-08-20"),           # last day of the window: new
                       ("p2", "anxiety", "2026-08-21"),        # index + 365 days: outside
                       ("p2", "depression", "2025-08-20")])    # before the index: held, not new
    y = nc.labels(["p0", "p1", "p2"], dx, IDX)
    assert y.loc["p0", "ckd"] == 1 and y.loc["p0", "hypertension"] == 0
    assert y.loc["p1", "copd"] == 1
    assert y.loc["p2"].sum() == 0


def test_inputs_read_only_diagnoses_before_the_index_date():
    dx = _dx(BEFORE)
    x = nc.features(_patients(), dx, IDX)
    assert list(x.columns) == nc.INPUT_COLS
    assert x.loc["p0", "has_hypertension"] == 1 and x.loc["p1", "has_asthma"] == 1   # a missing onset is before
    assert x.loc["p0", "n_conditions"] == 1   # a condition outside GROUPS is not counted
    later = _dx(BEFORE + [("p0", "ckd", "2025-08-21"), ("p1", "copd", "2026-01-01"), ("p2", "copd", "2030-01-01")])
    pd.testing.assert_frame_equal(nc.features(_patients(), later, IDX), x)
    # the same check catches a builder that reads into the label window
    leaky = nc.features(_patients(), later, IDX, cutoff=pd.Timestamp(IDX) + pd.Timedelta(days=nc.WINDOW_DAYS))
    with pytest.raises(AssertionError):
        pd.testing.assert_frame_equal(leaky, x)


def _planted(n=4000, seed=0):
    """Hypertension doubles as a cause: a patient with it gets new CKD far more often."""
    rng = np.random.default_rng(seed)
    pts = pd.DataFrame({"patient_id": [f"q{i}" for i in range(n)], "age": rng.integers(20, 90, n),
                        "gender_m": rng.integers(0, 2, n), "bmi": rng.normal(28, 5, n),
                        "smoker": rng.integers(0, 2, n), "n_sdoh_risks": rng.integers(0, 4, n)})
    htn = rng.random(n) < 0.4
    rows = [(p, "hypertension", "2024-01-01") for p in pts["patient_id"][htn]]
    ckd = rng.random(n) < np.where(htn, 0.5, 0.02)
    rows += [(p, "ckd", "2026-01-01") for p in pts["patient_id"][ckd]]
    dep = rng.random(n) < 0.1
    rows += [(p, "depression", "2026-02-01") for p in pts["patient_id"][dep]]
    dx = _dx(rows)
    return nc.features(pts, dx, IDX), nc.labels(pts["patient_id"], dx, IDX)


def test_logistic_regression_finds_planted_structure_the_frequency_baseline_misses():
    X, Y = _planted()
    tr, te = X.index[:3000], X.index[3000:]
    lr = nc.NextConditionsModel("logreg").fit(X.loc[tr], Y.loc[tr])
    freq = nc.NextConditionsModel("frequency").fit(X.loc[tr], Y.loc[tr])

    def first(model):
        return [[model.groups[j] for j in row][:1] for row in model.top(X.loc[te], k=1)]
    assert nc.hits(Y.loc[te], first(lr)).mean() > nc.hits(Y.loc[te], first(freq)).mean() + 0.1
    # never a group the patient already has
    held = X.loc[te, nc.HELD_COLS].to_numpy() > 0
    for i, row in enumerate(lr.top(X.loc[te])):
        assert not any(held[i, j] for j in row)
    # evidence in plain words: holding hypertension raised CKD's score
    p = X.loc[te][X.loc[te, "has_hypertension"] == 1].iloc[[0]]
    ckd = next(g for g in nc.predict(lr, p) if g["group"] == "ckd")
    assert ckd["icd10"] == "N18" and ckd["evidence"][0]["text"] == "already has high blood pressure"
    assert ckd["evidence"][0]["shap_value"] > 0


def test_lightgbm_contributions_and_the_frequency_baseline_evidence():
    X, Y = _planted(n=1500)
    gb = nc.NextConditionsModel("lightgbm").fit(X, Y)
    assert gb.contributions(X.iloc[:5], "ckd").shape == (5, len(nc.INPUT_COLS))
    freq = nc.NextConditionsModel("frequency").fit(X, Y)
    out = nc.predict(freq, X.iloc[[0]])
    assert len(out) == nc.TOP_K and all(g["evidence"] == [] for g in out)


def test_fixed_top_and_hits():
    Y = pd.DataFrame({"hypertension": [1, 0, 1, 0], "ckd": [0, 1, 0, 0], "copd": [0, 1, 1, 0],
                      **{g: 0 for g in nc.GROUPS if g not in ("hypertension", "ckd", "copd")}})
    assert nc.fixed_top(Y, k=2) == ["hypertension", "copd"]
    # the patient with no new group is not counted
    assert list(nc.hits(Y, [["ckd"], ["ckd"], ["asthma"], ["ckd"]])) == [0.0, 1.0, 0.0]


def test_the_candidate_file_loads_only_with_the_pinned_hash(tmp_path):
    X, Y = _planted(n=500)
    model = nc.NextConditionsModel("logreg").fit(X, Y)
    saved = nc.save(model, tmp_path)
    assert nc.load(tmp_path, "") is None   # no pinned hash: never loaded, whatever sits next to the file
    assert nc.load(tmp_path, "0" * 64) is None
    assert isinstance(nc.load(tmp_path, saved["sha256"]), nc.NextConditionsModel)
    # a tampered file with a matching sidecar is still refused: the sidecar is not trusted
    data = (tmp_path / nc.MODEL_FILE).read_bytes() + b"x"
    (tmp_path / nc.MODEL_FILE).write_bytes(data)
    import hashlib
    (tmp_path / (nc.MODEL_FILE + ".sha256")).write_text(hashlib.sha256(data).hexdigest())
    assert nc.load(tmp_path, saved["sha256"]) is None
    with patch("pickle.load") as unpickle:
        assert nc.load(tmp_path, saved["sha256"]) is None
        unpickle.assert_not_called()   # hashed before anything is unpickled


def test_the_block_without_a_model_or_patient_says_why():
    assert nc.block(None, {"patient_id": "p"}, [], IDX) == {
        "available": False, "reason": nc.NOT_INSTALLED}
    X, Y = _planted(n=500)
    model = nc.NextConditionsModel("logreg").fit(X, Y)
    assert nc.block(model, None, [], IDX)["available"] is False
    patient = _patients(1).iloc[0].to_dict()
    out = nc.block(model, patient, [{"patient_id": "p0", "condition": "hypertension", "onset_date": "2024-01-01"}],
                   IDX)
    assert out["available"] is True and out["window_days"] == 365
    assert "hypertension" not in [g["group"] for g in out["groups"]] and len(out["groups"]) == nc.TOP_K


BLOCK = {"available": True, "groups": [{"group": "ckd", "icd10": "N18", "name": "chronic kidney disease",
                                        "score": 0.2, "evidence": []}]}


def _predict(client, username):
    with patch.dict(main.MODELS, {"er_visit_30d": {"model": object()}}), \
            patch("app.main.get_patient_feature_status", new=AsyncMock(return_value=({"age": 66}, None))), \
            patch("app.main._predict_with_shap", return_value={"er_visit_30d": {"probability": 0.7}}):
        return client.post(f"/predict/{MRN[P1]}" if username == "admin" else f"/predict/{P1}",
                           headers=auth_header(_token(client, username))).json()


def test_predict_is_unchanged_with_the_setting_off(client, world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(main.settings, "next_conditions_enabled", False)
    spy = AsyncMock(return_value=BLOCK)
    monkeypatch.setattr(main, "_next_conditions", spy)
    pred = _predict(client, "physician")
    assert set(pred) == {"patient_id", "mrn", "predictions", "visibility"}
    spy.assert_not_awaited()


def test_predict_adds_next_conditions_with_the_setting_on(client, world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(main.settings, "next_conditions_enabled", True)
    spy = AsyncMock(return_value=BLOCK)
    monkeypatch.setattr(main, "_next_conditions", spy)
    assert _predict(client, "physician")["next_conditions"] == BLOCK
    # a role without the full clinical view neither gets the field nor triggers the lookup
    spy.reset_mock()
    assert "next_conditions" not in _predict(client, "admin")
    spy.assert_not_awaited()


def _record(client, username):
    with patch.dict(main.MODELS, {"er_visit_30d": {"model": object()}}), patch.object(main, "FEATURE_COLS", ["age"]), \
            patch("app.main._predictions_or_reason", new=AsyncMock(return_value={"er_visit_30d": {"probability": 0.7}})):
        ref = MRN[P1] if username == "admin" else P1
        return client.get(f"/patients/{ref}", headers=auth_header(_token(client, username))).json()


@pytest.mark.parametrize("enabled", [False, True])
def test_patient_record_follows_the_setting_and_the_role(client, world, monkeypatch, enabled):  # noqa: F811
    monkeypatch.setattr(main.settings, "next_conditions_enabled", enabled)
    spy = AsyncMock(return_value=BLOCK)
    monkeypatch.setattr(main, "_next_conditions", spy)
    physician = _record(client, "physician")
    assert "predictions" in physician
    assert (physician.get("next_conditions") == BLOCK) if enabled else ("next_conditions" not in physician)
    admin = _record(client, "admin")
    assert "predictions" in admin and "next_conditions" not in admin
    assert spy.await_count == (1 if enabled else 0)


def test_only_a_loaded_model_is_cached(monkeypatch, tmp_path):
    import asyncio
    X, Y = _planted(n=500)
    monkeypatch.setattr(main, "_NEXT_CONDITIONS", {})
    monkeypatch.setattr(main.settings, "model_dir", str(tmp_path))
    monkeypatch.setattr(nc, "for_patient", AsyncMock(side_effect=lambda m, p: {"model": m}))
    saved = nc.save(nc.NextConditionsModel("logreg").fit(X, Y), tmp_path)
    monkeypatch.setattr(main.settings, "next_conditions_sha256", "")
    assert asyncio.run(main._next_conditions(P1)) == {"model": None} and main._NEXT_CONDITIONS == {}
    monkeypatch.setattr(main.settings, "next_conditions_sha256", saved["sha256"])   # installed later
    assert isinstance(asyncio.run(main._next_conditions(P1))["model"], nc.NextConditionsModel)
    assert "model" in main._NEXT_CONDITIONS


def test_a_failing_next_conditions_block_leaves_the_response_intact(monkeypatch):
    import asyncio
    monkeypatch.setattr(main, "_NEXT_CONDITIONS", {"model": None})
    monkeypatch.setattr(nc, "for_patient", AsyncMock(side_effect=RuntimeError("db down")))
    assert asyncio.run(main._next_conditions(P1)) == {"available": False,
                                                       "reason": "next conditions could not be computed"}


@pytest.mark.postgres
def test_for_patient_reads_only_diagnoses_before_the_latest_encounter(pg_db):
    import uuid
    from datetime import timedelta

    from sqlalchemy import text
    pid, latest = str(uuid.uuid4()), date(2026, 8, 21)
    with pg_db.sync.begin() as conn:
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, mrn, age, gender, bmi, smoker, "
                          "n_sdoh_risks) VALUES (:p, 'F', 'L', 'T1', 70, 'M', 30, true, 1)"), {"p": pid})
        conn.execute(text("INSERT INTO encounters (encounter_id, patient_id, encounter_date, encounter_type) "
                          "VALUES (gen_random_uuid(), :p, :d, 'office')"), {"p": pid, "d": latest})
        for cond, days in (("hypertension", -50), ("ckd", 0), ("copd", 3)):
            conn.execute(text("INSERT INTO diagnoses (diagnosis_id, patient_id, condition, onset_date) "
                              "VALUES (gen_random_uuid(), :p, :c, :d)"), {"p": pid, "c": cond, "d": latest + timedelta(days)})
    X, Y = _planted(n=500)
    model = nc.NextConditionsModel("logreg").fit(X, Y)
    out = pg_db.run(nc.for_patient(model, pid))
    assert out["available"] is True and out["index_date"] == str(latest)
    groups = [g["group"] for g in out["groups"]]
    assert "hypertension" not in groups   # held before the index date
    row = nc.features(pd.DataFrame([{"patient_id": pid, "age": 70, "gender_m": 1, "bmi": 30.0, "smoker": 1,
                                     "n_sdoh_risks": 1}]),
                      _dx([(pid, "hypertension", latest - timedelta(50))]), latest)
    # identical to the inputs built from the hypertension row alone: ckd (on the index) and copd (after) are not read
    assert out["groups"] == nc.predict(model, row)


def test_evidence_words_and_the_own_flag_is_never_evidence():
    assert nc._value_words("has_copd", 0) == "does not have COPD"
    assert nc._value_words("smoker", 0) == "not a smoker" and nc._value_words("age", 71.0) == "age 71"
    X, Y = _planted(n=1500)
    lr = nc.NextConditionsModel("logreg").fit(X, Y)
    for i in range(20):
        for g in nc.predict(lr, X.iloc[[i]]):
            assert f"has_{g['group']}" not in [e["input"] for e in g["evidence"]]
