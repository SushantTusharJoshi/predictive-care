"""Real-data benchmark track (UCI Diabetes 130-US). No network: a small synthetic frame shaped like the file."""
import hashlib
import json
import zipfile

import numpy as np
import pandas as pd
import pytest

from app.ml import train as tr
from app.ml.benchmark import pipeline, report
from app.ml.benchmark import uci_diabetes as uci

DRUGS = ["metformin", "repaglinide", "nateglinide", "chlorpropamide", "glimepiride", "acetohexamide", "glipizide",
         "glyburide", "tolbutamide", "pioglitazone", "rosiglitazone", "acarbose", "miglitol", "troglitazone",
         "tolazamide", "examide", "citoglipton", "insulin", "glyburide-metformin", "glipizide-metformin",
         "glimepiride-pioglitazone", "metformin-rosiglitazone", "metformin-pioglitazone"]
DIAGS = ["250.83", "428", "786", "V57", "E909", "?", "715", "599", "162", "820", "574", "38"]


def synthetic_raw(n_patients: int = 1500, seed: int = 3) -> pd.DataFrame:
    """Same 50 columns and value codes as diabetic_data.csv, all strings; prior inpatient visits drive the label."""
    rng = np.random.default_rng(seed)
    visits = rng.choice([1, 1, 1, 2, 3], n_patients)
    pid = np.repeat(np.arange(100000, 100000 + n_patients), visits)
    n = len(pid)
    inpatient = rng.poisson(0.8, n)
    p = 1 / (1 + np.exp(-(-2.8 + 1.5 * inpatient)))
    readmitted = np.where(rng.random(n) < p, "<30", rng.choice([">30", "NO"], n))
    bands = [f"[{a}-{a + 10})" for a in range(0, 100, 10)]
    raw = pd.DataFrame({
        "encounter_id": [str(1000 + i) for i in range(n)],
        "patient_nbr": pid.astype(str),
        "race": rng.choice(["Caucasian", "AfricanAmerican", "?", "Hispanic", "Other", "Asian"], n),
        "gender": rng.choice(["Female", "Male"], n),
        "age": rng.choice(bands, n),
        "weight": "?",
        "admission_type_id": rng.choice(["1", "2", "3", "5", "6", "7", "8"], n),
        "discharge_disposition_id": rng.choice(["1", "3", "6", "11", "13"], n, p=[0.6, 0.2, 0.16, 0.02, 0.02]),
        "admission_source_id": rng.choice(["7", "1", "4", "17", "2", "6"], n),
        "time_in_hospital": rng.integers(1, 15, n).astype(str),
        "payer_code": "?", "medical_specialty": "?",
        "num_lab_procedures": rng.integers(1, 100, n).astype(str),
        "num_procedures": rng.integers(0, 6, n).astype(str),
        "num_medications": rng.integers(1, 60, n).astype(str),
        "number_outpatient": rng.poisson(0.4, n).astype(str),
        "number_emergency": rng.poisson(0.2, n).astype(str),
        "number_inpatient": inpatient.astype(str),
        "diag_1": rng.choice(DIAGS, n), "diag_2": rng.choice(DIAGS, n), "diag_3": rng.choice(DIAGS, n),
        "number_diagnoses": rng.integers(1, 17, n).astype(str),
        "max_glu_serum": rng.choice(["None", "Norm", ">200", ">300"], n, p=[0.85, 0.05, 0.05, 0.05]),
        "A1Cresult": rng.choice(["None", "Norm", ">7", ">8"], n),
    })
    for d in DRUGS:
        raw[d] = (rng.choice(["No", "Steady", "Up", "Down"], n) if d in ("insulin", "metformin", "glipizide")
                  else "No")
    raw["change"] = rng.choice(["No", "Ch"], n)
    raw["diabetesMed"] = rng.choice(["Yes", "No"], n)
    raw["readmitted"] = readmitted
    return raw


@pytest.fixture(scope="module")
def mapped():
    return uci.map_frame(synthetic_raw())


@pytest.fixture(scope="module")
def tuned_on():
    """Every frame pipeline.tune is handed during the run_tracks fixture."""
    return []


@pytest.fixture(scope="module")
def metrics(mapped, tuned_on):
    df, info = mapped
    real_tune = pipeline.tune

    def spy(train, *a, **k):
        tuned_on.append(train.copy())
        return real_tune(train, *a, **k)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(pipeline, "tune", spy)
        tracks = pipeline.run_tracks(df, info, n_configs=2, folds=3)
    return {"dataset": report.dataset_block(), **tracks}


class TestMapping:
    def test_raw_frame_has_the_dataset_columns(self):
        assert synthetic_raw(10).shape[1] == 50

    def test_features_and_keys(self, mapped):
        df, _ = mapped
        assert set(uci.FEATURE_COLS) <= set(df.columns)
        assert not set(uci.FEATURE_COLS) & {"race_group", "sex", "patient_id", "encounter_id", uci.LABEL}
        assert df[uci.FEATURE_COLS].notna().all().all()
        assert {"patient_id", "encounter_id", uci.LABEL, "race_group", "sex"} <= set(df.columns)

    def test_known_values(self):
        raw = synthetic_raw(5).iloc[:1].copy()
        raw.loc[:, ["age", "gender", "race", "admission_type_id", "A1Cresult", "insulin", "change", "diabetesMed",
                    "number_diagnoses", "num_medications", "number_outpatient", "number_emergency",
                    "number_inpatient", "num_lab_procedures", "discharge_disposition_id", "readmitted"]] = [
            "[70-80)", "Male", "AfricanAmerican", "7", ">8", "Down", "Ch", "Yes",
            "9", "18", "2", "1", "3", "41", "1", "<30"]
        row = uci.map_frame(raw)[0].iloc[0]
        assert row.age == 75 and row.gender_m == 1
        assert row.race_african_american == 1 and row.race_caucasian == 0 and row.race_group == "african_american"
        assert row.admission_emergency == 1 and row.admission_urgent == 0     # 7 Trauma Center counts as emergency
        assert (row.a1c_gt8, row.a1c_gt7, row.a1c_norm) == (1, 0, 0)
        assert (row.insulin_prescribed, row.insulin_up, row.insulin_down) == (1, 0, 1)
        assert row.diabetes_med_change == 1 and row.diabetes_med == 1
        assert (row.n_diagnoses, row.n_active_meds, row.n_lab_procedures) == (9, 18, 41)
        assert (row.n_outpatient_prior_year, row.n_emergency_prior_year, row.n_inpatient_prior_year) == (2, 1, 3)

    def test_a1c_not_measured_is_all_zero(self):
        raw = synthetic_raw(5).iloc[:1].copy()
        raw["A1Cresult"] = "None"
        row = uci.map_frame(raw)[0].iloc[0]
        assert (row.a1c_norm, row.a1c_gt7, row.a1c_gt8) == (0, 0, 0)

    def test_expired_hospice_and_unknown_gender_are_dropped(self):
        raw = synthetic_raw(200)
        raw.loc[raw.index[:3], "gender"] = "Unknown/Invalid"
        raw.loc[raw.index[:3], "discharge_disposition_id"] = "1"
        df, info = uci.map_frame(raw)
        excluded = raw.discharge_disposition_id.isin(uci.EXCLUDED_DISCHARGE_IDS)
        assert info["dropped_expired_or_hospice"] == int(excluded.sum())
        assert info["dropped_unknown_gender"] == 3
        assert len(df) == len(raw) - int(excluded.sum()) - 3 == info["rows_used"]
        assert set(df.sex) <= {"male", "female"}

    def test_unknown_values_are_refused(self):
        raw = synthetic_raw(5)
        raw.loc[raw.index[0], "readmitted"] = "maybe"
        with pytest.raises(ValueError, match="readmitted"):
            uci.map_frame(raw)
        raw = synthetic_raw(5)
        raw.loc[raw.index[0], "age"] = "70-80"
        with pytest.raises(ValueError, match="age band"):
            uci.map_frame(raw)

    def test_every_live_feature_is_mapped_or_listed_as_missing(self):
        mapped_ours = {o for o, _, _ in uci.MAPPING if not o.startswith("(")}
        missing = " ".join(o for o, _ in uci.NO_EQUIVALENT_OURS)
        for f in tr.FEATURE_COLS:
            listed = f in mapped_ours or f in missing or (f.startswith("insurance_") and "insurance_*" in missing)
            assert listed, f"{f} is neither mapped nor listed as missing"


class TestLabel:
    def test_only_under_30_is_positive(self):
        raw = synthetic_raw(30).iloc[:3].copy()
        raw["discharge_disposition_id"] = "1"
        raw["gender"] = "Female"
        raw["readmitted"] = ["<30", ">30", "NO"]
        df, info = uci.map_frame(raw)
        assert df[uci.LABEL].tolist() == [1, 0, 0]
        assert info["positives"] == 1 and info["positive_rate"] == pytest.approx(1 / 3, abs=1e-4)


class TestPatientSplit:
    def test_no_patient_in_two_slices(self, mapped):
        df, _ = mapped
        assert df.patient_id.duplicated().any()            # the frame has repeat patients to split
        a, b, c = pipeline.patient_split(df)
        ids = [set(s.patient_id) for s in (a, b, c)]
        assert not (ids[0] & ids[1] or ids[0] & ids[2] or ids[1] & ids[2])
        assert len(a) + len(b) + len(c) == len(df)

    def test_patients_cut_70_10_20_and_reproducible(self, mapped):
        df, _ = mapped
        a, b, c = pipeline.patient_split(df)
        n = df.patient_id.nunique()
        assert [s.patient_id.nunique() for s in (a, b, c)] == [round(n * 0.7), round(n * 0.8) - round(n * 0.7),
                                                                n - round(n * 0.8)]
        a2, _, _ = pipeline.patient_split(df.sample(frac=1, random_state=9))
        assert set(a.patient_id) == set(a2.patient_id)    # row order does not change the cut

    def test_first_encounters_keeps_one_row_per_patient(self, mapped):
        df, _ = mapped
        first = uci.first_encounters(df)
        assert len(first) == df.patient_id.nunique() and not first.patient_id.duplicated().any()
        lowest = df.assign(e=df.encounter_id.astype(int)).groupby("patient_id").e.min()
        assert (first.set_index("patient_id").encounter_id.astype(int) == lowest.loc[first.patient_id].values).all()


class TestPipelineAndReport:
    def test_reuses_the_live_selection_rules(self, metrics):
        res = metrics["main"]["result"]
        assert set(res["candidates"]) == {"logreg", "xgboost", "lightgbm", "ensemble"}
        assert res["threshold"]["chosen_on"] == "calibration slice" and res["threshold"]["rule"] == "max F1"
        assert res["selected_by"] == "ROC-AUC on the calibration slice"
        assert metrics["main"]["split"]["group"] == "patient_nbr"

    def test_recovers_the_planted_signal(self, metrics):
        assert metrics["main"]["result"]["test"]["roc_auc"] > 0.6

    def test_intervals_and_groups(self, metrics):
        res = metrics["main"]["result"]
        lo, hi = res["test_intervals"]["roc_auc_95"]
        assert lo <= res["test"]["roc_auc"] <= hi
        assert [g["by"] for g in res["groups"]] == ["race_group", "sex"]

    def test_report_has_every_required_part(self, metrics):
        md = report.build(metrics)
        res = metrics["main"]["result"]
        for text in ("CC BY 4.0", "https://doi.org/10.24432/C5230J", uci.ARCHIVE_SHA256, report.STATEMENT,
                     "ROC-AUC", "PR-AUC", "F1 at chosen threshold", "Brier", "Reliability", "ECE",
                     "## Comparison with published work", "## Column mapping", "no equivalent",
                     f"{metrics['main']['data']['rows_used']:,}", "patient_nbr",
                     "## Both tracks side by side", "## Full-feature track", "## Leakage checks",
                     "### Hyperparameters (training slice only)", "### Rates by group, both tracks",
                     "https://doi.org/10.1155/2014/781670", "390-459, 785", "paired bootstrap",
                     metrics["comparison"]["test_ids_sha256_16"]):
            assert text in md, text
        assert f"{res['test']['roc_auc']:.3f}" in md
        assert f"{metrics['full']['result']['test']['roc_auc']:.3f}" in md
        for c in uci.FULL_EXTRA_COLS:
            assert c in md or c.rsplit("_", 1)[0] in md, c
        for _, url, _ in report.PUBLISHED:
            assert url.startswith("https://") and url in md
        assert chr(0x2014) not in md                          # no em dashes

    def test_metrics_are_json(self, metrics):
        back = json.loads(json.dumps(metrics))
        assert back["main"]["result"]["selected"] in back["main"]["result"]["candidates"]


def _raw_row(**values) -> pd.DataFrame:
    raw = synthetic_raw(5).iloc[:1].copy()
    raw["discharge_disposition_id"], raw["gender"] = "1", "Female"
    for k, v in values.items():
        raw[k] = v
    return raw


class TestFullFeatures:
    def test_full_features_extend_the_pipeline_ones(self, mapped):
        df, _ = mapped
        assert uci.FULL_FEATURE_COLS[:len(uci.FEATURE_COLS)] == uci.FEATURE_COLS
        assert len(set(uci.FULL_FEATURE_COLS)) == len(uci.FULL_FEATURE_COLS)
        assert set(uci.FULL_FEATURE_COLS) <= set(df.columns)
        keys = {"race_group", "sex", "patient_id", "encounter_id", uci.LABEL, "readmit_any"}
        assert not set(uci.FULL_FEATURE_COLS) & keys
        assert df[uci.FULL_FEATURE_COLS].notna().all().all()

    @pytest.mark.parametrize("code,group", [
        ("390", "circulatory"), ("459.9", "circulatory"), ("785", "circulatory"), ("428", "circulatory"),
        ("460", "respiratory"), ("786.05", "respiratory"), ("519", "respiratory"),
        ("520", "digestive"), ("787", "digestive"), ("579", "digestive"),
        ("250", "diabetes"), ("250.83", "diabetes"), ("249", "other"), ("251", "other"),
        ("800", "injury"), ("999", "injury"), ("710", "musculoskeletal"), ("739", "musculoskeletal"),
        ("580", "genitourinary"), ("629", "genitourinary"), ("788", "genitourinary"),
        ("140", "neoplasms"), ("239", "neoplasms"), ("240", "other"), ("38", "other"), ("789", "other"),
        ("V57", "other"), ("V45.81", "other"), ("E909", "other"), ("?", None)])
    def test_icd9_groups_follow_strack_table_2(self, code, group):
        assert uci.icd9_group(code) == group

    @pytest.mark.parametrize("bad", ["428x", "", "V5", "E90", "1234", "Q12"])
    def test_unknown_icd9_format_is_refused(self, bad):
        with pytest.raises(ValueError, match="ICD-9"):
            uci.icd9_group(bad)

    def test_known_full_values(self):
        raw = _raw_row(discharge_disposition_id="22", admission_source_id="4", time_in_hospital="9",
                       diag_1="428", diag_2="250.01", diag_3="428.2", max_glu_serum=">300",
                       metformin="Up", glipizide="Down", insulin="Steady")
        row = uci.map_frame(raw)[0].iloc[0]
        assert row.discharge_rehab == 1 and row.discharge_home == 0
        assert row.source_transfer == 1 and row.source_emergency_room == 0
        assert row.time_in_hospital == 9
        assert row.dx1_circulatory == 1 and row.dx1_diabetes == 0
        assert (row.dx_secondary_circulatory, row.dx_secondary_diabetes, row.dx_secondary_other) == (1, 1, 0)
        assert (row.glu_gt300, row.glu_gt200, row.glu_norm) == (1, 0, 0)
        assert row.n_meds_changed == 2

    def test_not_measured_and_missing_are_all_zero(self):
        row = uci.map_frame(_raw_row(max_glu_serum="None", diag_1="?", diag_2="?", diag_3="?"))[0].iloc[0]
        assert row[[f"glu_{v}" for v in ("norm", "gt200", "gt300")]].sum() == 0
        assert row[[c for c in uci.FULL_EXTRA_COLS if c.startswith("dx")]].sum() == 0

    def test_every_code_in_ids_mapping_is_grouped(self):
        discharge = {str(i) for i in range(1, 31)}           # IDS_mapping.csv lists 1 to 30
        assert set(uci.DISCHARGE) | uci.EXCLUDED_DISCHARGE_IDS == discharge
        assert not set(uci.DISCHARGE) & uci.EXCLUDED_DISCHARGE_IDS
        source = {str(i) for i in range(1, 27)} - {"16"}     # 16 is not in the file's mapping
        assert set(uci.ADMISSION_SOURCE) == source
        assert set(uci.DISCHARGE.values()) == set(uci.DISCHARGE_GROUPS)
        assert set(uci.ADMISSION_SOURCE.values()) == set(uci.ADMISSION_SOURCE_GROUPS)

    @pytest.mark.parametrize("col,value", [("discharge_disposition_id", "99"), ("admission_source_id", "16"),
                                           ("max_glu_serum", ">400"), ("metformin", "Maybe"), ("diag_2", "abc")])
    def test_unknown_values_are_refused(self, col, value):
        with pytest.raises(ValueError):
            uci.map_frame(_raw_row(**{col: value}))


def _brute_force_history(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for _, r in df.iterrows():
        earlier = df[(df.patient_id == r.patient_id) & (df.encounter_id.astype(int) < int(r.encounter_id))]
        rows.append([len(earlier), int(earlier[uci.LABEL].sum()), int(earlier.time_in_hospital.sum())])
    return pd.DataFrame(rows, columns=uci.HISTORY_COLS, index=df.index)


@pytest.fixture(scope="module")
def small():
    """Few patients with repeat stays, rows shuffled so file order is not encounter order."""
    return synthetic_raw(150, seed=11).sample(frac=1, random_state=4).reset_index(drop=True)


class TestHistoryNoLeakage:
    """History features use only the same patient's earlier encounters: never later ones, never the row's own label."""

    def test_matches_a_brute_force_rebuild_from_earlier_encounters(self, small):
        df = uci.map_frame(small)[0]
        assert (df.prior_encounters > 0).any() and (df.prior_readmit_30d > 0).any()
        pd.testing.assert_frame_equal(df[uci.HISTORY_COLS], _brute_force_history(df), check_dtype=False)

    def test_later_encounters_and_own_label_do_not_move_history(self, small):
        base = uci.map_frame(small)[0].set_index("encounter_id")[uci.HISTORY_COLS]
        rng = np.random.default_rng(0)
        for i in rng.choice(len(small), 25, replace=False):
            raw = small.copy()
            enc, pid = int(raw.at[i, "encounter_id"]), raw.at[i, "patient_nbr"]
            raw.at[i, "readmitted"] = "NO" if raw.at[i, "readmitted"] == "<30" else "<30"
            raw.at[i, "time_in_hospital"] = "14" if raw.at[i, "time_in_hospital"] != "14" else "1"
            later = raw.iloc[[i]].assign(encounter_id=str(10**7 + i), readmitted="<30")   # a new, later stay
            after = uci.map_frame(pd.concat([raw, later], ignore_index=True))[0].set_index("encounter_id")
            after = after.loc[base.index, uci.HISTORY_COLS]
            moved = (after != base).any(axis=1)
            same_patient_later = (small.set_index("encounter_id").patient_nbr.loc[base.index] == pid) & \
                (base.index.astype(int) > enc)
            assert not (moved & ~same_patient_later).any(), "history moved for a row that is not later"
            assert not moved.loc[str(enc)], "a row's own label or stay changed its own history"

    def test_ids_are_compared_as_numbers(self):
        raw = pd.concat([_raw_row(encounter_id="1000", readmitted="NO"), _raw_row(encounter_id="999", readmitted="<30")],
                        ignore_index=True)
        raw["patient_nbr"] = "7"
        df = uci.map_frame(raw)[0].set_index("encounter_id")
        assert df.loc["999", "prior_encounters"] == 0
        assert (df.loc["1000", "prior_encounters"], df.loc["1000", "prior_readmit_30d"]) == (1, 1)

    def test_row_order_does_not_matter(self, small):
        a = uci.map_frame(small)[0].set_index("encounter_id")[uci.HISTORY_COLS]
        b = uci.map_frame(small.iloc[::-1])[0].set_index("encounter_id")[uci.HISTORY_COLS]
        pd.testing.assert_frame_equal(a.sort_index(), b.sort_index())

    def test_duplicate_encounter_ids_are_refused(self):
        raw = pd.concat([_raw_row(encounter_id="5"), _raw_row(encounter_id="5")], ignore_index=True)
        with pytest.raises(ValueError, match="encounter_id"):
            uci.map_frame(raw)

    def test_first_encounters_have_no_history(self, mapped):
        first = uci.first_encounters(mapped[0])
        assert (first[uci.HISTORY_COLS] == 0).all().all()


class TestTuning:
    def test_tuning_sees_only_the_training_slice(self, mapped, metrics, tuned_on):
        df, _ = mapped
        train, cal, test = pipeline.patient_split(df)
        assert len(tuned_on) == 1
        seen = tuned_on[0]
        assert sorted(seen.encounter_id) == sorted(train.encounter_id)
        assert not set(seen.patient_id) & (set(cal.patient_id) | set(test.patient_id))
        assert metrics["full"]["tuning"]["rows"] == metrics["full"]["split"]["train"]["rows"]

    def test_folds_keep_each_patient_in_one_fold(self, mapped):
        train = pipeline.patient_split(mapped[0])[0]
        folds = pipeline.grouped_folds(train, uci.LABEL, 3)
        pid = train.patient_id.to_numpy()
        for a, b in folds:
            assert not set(pid[a]) & set(pid[b])
        assert sorted(np.concatenate([b for _, b in folds]).tolist()) == list(range(len(train)))

    def test_live_settings_come_first_and_match_fit_candidates(self, mapped):
        for algorithm in ("logreg", "xgboost", "lightgbm"):
            configs = pipeline._configs(algorithm, 5)
            assert configs[0] == pipeline.LIVE_SETTINGS[algorithm]
            assert len(configs) == len({json.dumps(c, sort_keys=True) for c in configs})
        df = mapped[0]
        X, y = df[uci.FEATURE_COLS].astype(float), df[uci.LABEL]
        live = tr.fit_candidates(X, y)
        ours = pipeline.fit_tuned(pipeline.LIVE_SETTINGS)(X, y)
        for name in ("logreg", "xgboost", "lightgbm", "ensemble"):     # same settings, same scores
            np.testing.assert_allclose(ours[name].raw_proba(X), live[name].raw_proba(X), rtol=1e-6)


class TestTracks:
    def test_both_tracks_score_the_same_test_patients(self, metrics):
        c = metrics["comparison"]
        assert c["same_test_encounters"] and c["test_encounters"] == metrics["main"]["split"]["test"]["rows"]
        assert metrics["full"]["split"]["test"] == metrics["main"]["split"]["test"]
        assert metrics["full_first_encounter"]["split"]["test"] == metrics["first_encounter"]["split"]["test"]

    def test_full_track_uses_the_full_feature_list(self, metrics):
        assert metrics["full"]["feature_cols"] == uci.FULL_FEATURE_COLS
        assert metrics["main"]["feature_cols"] == uci.FEATURE_COLS
        assert metrics["full"]["result"]["test"]["roc_auc"] > 0.6

    def test_leakage_checks_pass_on_synthetic_data(self, metrics):
        lk = metrics["leakage"]
        assert lk["patients_in_two_slices"] == 0 and lk["patients_in_two_tuning_folds"] == 0
        assert lk["first_encounter_test_patients_same"] and lk["tuning_rows_equal_train_rows"]
        assert lk["first_encounters_with_history"] == 0
        assert {r["feature"] for r in lk["single_feature_screen"]["top"]} <= set(uci.FULL_FEATURE_COLS)

    def test_paired_bootstrap(self):
        rng = np.random.default_rng(1)
        y = rng.integers(0, 2, 400)
        pid = np.repeat(np.arange(200), 2)
        p = rng.random(400)
        same = pipeline.paired_bootstrap(pid, y, p, p, rounds=50)
        assert same["roc_auc_diff_95"] == [0.0, 0.0] and same["pr_auc_diff_95"] == [0.0, 0.0]
        better = pipeline.paired_bootstrap(pid, y, p, y + 0.1 * p, rounds=50)
        assert better["roc_auc_diff_95"][0] > 0

    def test_chronology_check_tells_order_from_reversed(self):
        rows = []
        for pid in range(300):      # three stays in time order: <30, <30, then no readmission
            for k, (y, inpatient_before) in enumerate([(1, 0), (1, 1), (0, 1)]):
                rows.append({"patient_id": str(pid), "encounter_id": str(3 * pid + k), uci.LABEL: y,
                             "readmit_any": y, "n_inpatient_prior_year": inpatient_before})
        ch = pipeline.chronology_check(pd.DataFrame(rows))
        assert ch["non_last_with_readmission_label"] == 1 and ch["last_with_readmission_label"] == 0
        assert ch["after_lt30_with_prior_inpatient"] == 1 and ch["after_lt30_with_prior_inpatient_reversed"] == 0


class TestFetch:
    """The download is never run in CI; checksum and extraction are checked on a local zip."""

    def _zip(self, tmp_path, extra=None):
        src = tmp_path / "src.zip"
        with zipfile.ZipFile(src, "w") as z:
            z.writestr(uci.DATA_CSV, "a,b\n1,2\n")
            z.writestr("IDS_mapping.csv", "x\n")
            for name, body in (extra or {}).items():
                z.writestr(name, body)
        return src

    def test_wrong_checksum_is_refused(self, tmp_path):
        src = self._zip(tmp_path)
        with pytest.raises(ValueError, match="sha256 mismatch"):
            uci.verify(src, "0" * 64)
        assert uci.verify(src, hashlib.sha256(src.read_bytes()).hexdigest())

    def test_only_expected_members_are_extracted(self, tmp_path):
        src = self._zip(tmp_path, {"../evil.py": "print(1)", "json.py": "x"})
        out = tmp_path / "out"
        out.mkdir()
        written = uci.extract(src, out)
        assert sorted(p.name for p in written) == sorted(uci.MEMBERS)
        assert sorted(p.name for p in out.iterdir()) == sorted(uci.MEMBERS)
        assert not (tmp_path / "evil.py").exists()

    def test_verified_copy_is_not_downloaded_again(self, tmp_path, monkeypatch):
        dest = tmp_path / "data"
        dest.mkdir()
        archive = dest / uci.ARCHIVE_NAME
        archive.write_bytes(self._zip(tmp_path).read_bytes())

        def no_network(*a, **k):
            raise AssertionError("download attempted")
        monkeypatch.setattr(uci, "download", no_network)
        out = uci.fetch(dest, expected_sha256=hashlib.sha256(archive.read_bytes()).hexdigest())
        assert out["downloaded"] is False and sorted(out["extracted"]) == sorted(uci.MEMBERS)

    def test_download_stops_past_the_size_limit(self, tmp_path, monkeypatch):
        class Resp:
            headers = {}
            chunks = [b"x" * 600, b"x" * 600]

            def read(self, n):
                return self.chunks.pop(0) if self.chunks else b""

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        monkeypatch.setattr(uci.urllib.request, "urlopen", lambda *a, **k: Resp())
        with pytest.raises(ValueError, match="byte limit"):
            uci.download(tmp_path, max_bytes=1000)
        assert list(tmp_path.iterdir()) == []
