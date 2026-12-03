"""NFR-4.1.5 bias audit (app/ml/train.py bias_audit): groups by archetype, age band, gender and insurance type on the
test slice, AUC gaps above 0.05 flagged, small groups marked. Reporting only: training picks the same model, the same
calibration and the same threshold with or without it."""
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from app.ml import train as tr


def _frame(n_per_group=400, seed=0):
    """Two age groups and two insurance groups; the scores separate outcomes well for one age group only."""
    rng = np.random.default_rng(seed)
    rows = []
    for age, sharp in ((30, True), (70, False)):
        y = (rng.random(n_per_group) < 0.3).astype(int)
        p = np.clip(rng.random(n_per_group) * 0.5 + (0.45 * y if sharp else 0.05 * y), 0, 1)
        rows.append(pd.DataFrame({"age": age, "gender_m": rng.integers(0, 2, n_per_group), "y": y, "p": p,
                                  "insurance_medicaid": 0, "insurance_medicare": int(age >= 65),
                                  "insurance_private": int(age < 65), "insurance_uninsured": 0,
                                  "adherence_archetype": "good"}))
    return pd.concat(rows, ignore_index=True)


class TestGroups:
    def test_age_bands_gender_and_insurance(self):
        df = pd.DataFrame({"age": [20, 44, 45, 64, 65, 79, 80, None], "gender_m": [1, 0, 1, 0, 1, 0, 1, 0],
                           "insurance_medicaid": [1, 0, 0, 0, 0, 0, 0, 0], "insurance_medicare": [0, 0, 0, 0, 1, 1, 1, 0],
                           "insurance_private": [0, 1, 1, 1, 0, 0, 0, 0], "insurance_uninsured": [0] * 8})
        g = tr.demographic_groups(df)
        assert list(g["age_band"]) == ["under 45", "under 45", "45 to 64", "45 to 64", "65 to 79", "65 to 79",
                                       "80 and over", "age unknown"]
        assert list(g["gender"])[:2] == ["M", "not M (female or not recorded)"]
        assert list(g["insurance_type"]) == ["medicaid", "private", "private", "private", "medicare", "medicare",
                                             "medicare", "employer, other or not recorded"]
        assert "adherence_archetype" not in g   # only grouped when the frame has it


class TestDisparities:
    def test_a_gap_above_005_is_flagged_and_review_is_needed(self):
        df = _frame()
        out = tr.bias_audit(df, df.y, df.p, 0.5)
        age = out["dimensions"]["age_band"]
        assert age["by"] == "age_band" and age["slice"] == "test"
        assert len(age["pairs"]) == 1 and age["flagged"] == age["pairs"]
        assert age["pairs"][0]["gap"] > 0.05 and set(age["pairs"][0]["groups"]) == {"under 45", "65 to 79"}
        assert out["dimensions"]["insurance_type"]["flagged"]          # the same split, seen through insurance
        assert out["review_needed"] is True

    def test_similar_groups_are_not_flagged(self):
        rng = np.random.default_rng(1)
        n = 2000
        y = (rng.random(n) < 0.3).astype(int)
        p = np.clip(rng.random(n) * 0.5 + 0.3 * y, 0, 1)
        df = pd.DataFrame({"gender_m": rng.integers(0, 2, n), "y": y, "p": p})
        gender = tr.bias_audit(df, df.y, df.p, 0.5)["dimensions"]["gender"]
        assert gender["pairs"] and not gender["flagged"] and gender["pairs"][0]["gap"] <= 0.05

    def test_small_groups_are_marked_and_never_compared(self):
        df = _frame()
        tiny = pd.DataFrame({"age": [85] * 30, "gender_m": 1, "y": [1] * 3 + [0] * 27, "p": [0.9] * 3 + [0.1] * 27,
                             "insurance_medicaid": 0, "insurance_medicare": 1, "insurance_private": 0,
                             "insurance_uninsured": 0, "adherence_archetype": "good"})
        df = pd.concat([df, tiny], ignore_index=True)
        age = tr.bias_audit(df, df.y, df.p, 0.5)["dimensions"]["age_band"]
        small = next(g for g in age["groups"] if g["group"] == "80 and over")
        assert small["auc_stable"] is False and small["enough_data"] is False
        assert "80 and over" in age["too_small"]
        assert all("80 and over" not in pair["groups"] for pair in age["pairs"])

    def test_a_group_with_one_class_has_no_auc(self):
        out = tr.auc_disparities([{"group": "a", "n": 100, "positives": 0, "roc_auc": None},
                                  {"group": "b", "n": 100, "positives": 40, "roc_auc": 0.7}])
        assert out["pairs"] == [] and out["too_small"] == ["a"]


class TestReportingOnly:
    @pytest.fixture(scope="class")
    def cohort(self):
        return tr.load_memory(n=900, seed=21)

    def test_training_report_has_every_dimension(self, cohort, tmp_path):
        df, info = cohort
        metrics = tr.run(df, info, tmp_path, version="bias-a")
        audit = metrics["targets"]["care_need_90d"]["bias_audit"]
        assert set(audit["dimensions"]) == {"adherence_archetype", "age_band", "gender", "insurance_type"}
        n_test = metrics["split"]["test"]["n"]
        assert all(sum(g["n"] for g in d["groups"]) == n_test for d in audit["dimensions"].values())

    def test_selection_calibration_and_threshold_do_not_change(self, cohort, tmp_path):
        df, info = cohort
        with_audit = tr.run(df, info, tmp_path / "a", version="bias-b")
        with patch.object(tr, "bias_audit", return_value=None):
            without = tr.run(df, info, tmp_path / "b", version="bias-c")
        for t in tr.TARGETS:
            a, b = with_audit["targets"][t], without["targets"][t]
            assert a["selected"] == b["selected"] and a["calibration"] == b["calibration"]
            assert a["test"]["threshold"] == b["test"]["threshold"] and a["test"]["roc_auc"] == b["test"]["roc_auc"]


class TestRaceAndEthnicity:
    """The data has patients.race and patients.ethnicity; they are audit groups only, never inputs or gate groups."""

    def _frame(self, seed=3, n=400):
        rng = np.random.default_rng(seed)
        rows = []
        for race, sharp in (("white", True), ("black", False)):
            y = (rng.random(n) < 0.3).astype(int)
            p = np.clip(rng.random(n) * 0.5 + (0.45 * y if sharp else 0.05 * y), 0, 1)
            rows.append(pd.DataFrame({"race": race, "ethnicity": rng.choice(["hispanic", "non-hispanic"], n),
                                      "y": y, "p": p}))
        return pd.concat(rows, ignore_index=True)

    def test_race_gap_above_005_is_flagged_for_review_in_words(self):
        df = self._frame()
        audit = tr.bias_audit(df, df.y, df.p, 0.5)
        race = audit["dimensions"]["race"]
        assert race["flagged"] and race["flagged"][0]["gap"] > 0.05
        assert audit["review_needed"] is True and audit["race_ethnicity"] == "reported"
        assert any(f.startswith("race: ") and "above 0.05, review needed" in f for f in audit["review_flags"])
        assert "ethnicity" in audit["dimensions"]

    def test_missing_race_is_not_recorded(self):
        df = pd.DataFrame({"race": ["white", None, ""], "ethnicity": ["hispanic", " ", None]})
        g = tr.audit_only_groups(df)
        assert list(g["race"]) == ["white", "not recorded", "not recorded"]
        assert list(g["ethnicity"]) == ["hispanic", "not recorded", "not recorded"]

    def test_without_the_columns_the_audit_says_so(self):
        df = _frame()
        audit = tr.bias_audit(df, df.y, df.p, 0.5)
        assert "race" not in audit["dimensions"]
        assert audit["race_ethnicity"].startswith("not in this frame")

    def test_never_a_model_input_and_not_a_gate_group(self):
        assert not set(tr.AUDIT_ONLY_COLS) & set(tr.FEATURE_COLS)
        assert set(tr.demographic_groups(self._frame())) == set()   # the promotion gate reads only these
        assert "AS race" in tr.POSTGRES_SQL and "AS ethnicity" in tr.POSTGRES_SQL

    def test_promotion_gate_groups_ignore_race(self):
        from app.ml.retrain import _group_aucs
        df = self._frame().assign(age=50)
        stable, _ = _group_aucs(df, df.y.to_numpy(), df.p.to_numpy())
        assert {dim for dim, _ in stable} == {"age_band"}

    def test_race_groups_under_11_patients_show_no_counts_or_rates(self):
        df = pd.concat([self._frame(), pd.DataFrame({"race": ["native_american"] * 7, "ethnicity": "hispanic",
                                                     "y": [1, 0, 0, 1, 0, 0, 0], "p": [0.9, 0.1] * 3 + [0.2]})],
                       ignore_index=True)
        audit = tr.bias_audit(df, df.y, df.p, 0.5)
        small = next(g for g in audit["dimensions"]["race"]["groups"] if g["group"] == "native_american")
        assert small["suppressed"] == "fewer than 11"
        assert all(small[k] is None for k in tr.SUPPRESSED_FIELDS)
        big = next(g for g in audit["dimensions"]["race"]["groups"] if g["group"] == "white")
        assert "suppressed" not in big and big["n"] == 400
        assert "native_american" in audit["dimensions"]["race"]["too_small"]
        # the other dimensions are reported as before
        assert all("suppressed" not in g for d in ("ethnicity",) for g in audit["dimensions"][d]["groups"]
                   if g["n"] >= tr.MIN_CELL)
