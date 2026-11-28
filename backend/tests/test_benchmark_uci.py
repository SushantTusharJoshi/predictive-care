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
        "admission_source_id": "7",
        "time_in_hospital": rng.integers(1, 15, n).astype(str),
        "payer_code": "?", "medical_specialty": "?",
        "num_lab_procedures": rng.integers(1, 100, n).astype(str),
        "num_procedures": rng.integers(0, 6, n).astype(str),
        "num_medications": rng.integers(1, 60, n).astype(str),
        "number_outpatient": rng.poisson(0.4, n).astype(str),
        "number_emergency": rng.poisson(0.2, n).astype(str),
        "number_inpatient": inpatient.astype(str),
        "diag_1": "250.83", "diag_2": "?", "diag_3": "?",
        "number_diagnoses": rng.integers(1, 17, n).astype(str),
        "max_glu_serum": "None",
        "A1Cresult": rng.choice(["None", "Norm", ">7", ">8"], n),
    })
    for d in DRUGS:
        raw[d] = rng.choice(["No", "Steady", "Up", "Down"], n) if d == "insulin" else "No"
    raw["change"] = rng.choice(["No", "Ch"], n)
    raw["diabetesMed"] = rng.choice(["Yes", "No"], n)
    raw["readmitted"] = readmitted
    return raw


@pytest.fixture(scope="module")
def mapped():
    return uci.map_frame(synthetic_raw())


@pytest.fixture(scope="module")
def metrics(mapped):
    df, info = mapped
    main = pipeline.run(df, info, cohort="all encounters")
    first = pipeline.run(uci.first_encounters(df), info, cohort="first encounter per patient")
    return {"dataset": report.dataset_block(), "main": main, "first_encounter": first}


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
                     f"{metrics['main']['data']['rows_used']:,}", "patient_nbr"):
            assert text in md, text
        assert f"{res['test']['roc_auc']:.3f}" in md
        for _, url, _ in report.PUBLISHED:
            assert url.startswith("https://") and url in md
        assert chr(0x2014) not in md                          # no em dashes

    def test_metrics_are_json(self, metrics):
        back = json.loads(json.dumps(metrics))
        assert back["main"]["result"]["selected"] in back["main"]["result"]["candidates"]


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
