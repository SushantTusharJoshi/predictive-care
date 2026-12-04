"""Research seed: selection rate (demographic parity) and true positive rate (equal opportunity) per group in the
NFR-4.1.5 bias audit (app/ml/train.py parity_gaps). Largest gap per dimension, flagged above 0.05; a group with fewer
than 30 positives shows "too few cases" and no rate. Reporting only: the existing audit fields are unchanged."""
import numpy as np
import pandas as pd

from app.ml import train as tr


def _row(group, positives, flagged_rate, recall):
    return {"group": group, "n": 400, "positives": positives, "flagged_rate": flagged_rate, "recall": recall}


class TestParityGaps:
    def test_largest_gap_per_rate_and_flag_above_005(self):
        out = tr.parity_gaps([_row("a", 60, 0.30, 0.70), _row("b", 50, 0.22, 0.68), _row("c", 40, 0.27, 0.66)])
        assert out["selection_rate_gap"] == {"gap": 0.08, "highest": "a", "lowest": "b", "flagged": True}
        assert out["true_positive_rate_gap"] == {"gap": 0.04, "highest": "a", "lowest": "c", "flagged": False}
        assert out["max_gap"] == 0.05 and out["min_positives"] == 30

    def test_gap_of_exactly_005_is_not_flagged(self):
        out = tr.parity_gaps([_row("a", 30, 0.30, 0.70), _row("b", 30, 0.25, 0.65)])
        assert out["selection_rate_gap"]["flagged"] is False and out["true_positive_rate_gap"]["flagged"] is False

    def test_under_30_positives_is_too_few_cases_and_never_compared(self):
        out = tr.parity_gaps([_row("a", 60, 0.30, 0.70), _row("small", 29, 0.90, 0.10), _row("b", 30, 0.29, 0.69)])
        small = next(g for g in out["groups"] if g["group"] == "small")
        assert small == {"group": "small", "enough_cases": False, "selection_rate": None, "true_positive_rate": None,
                         "note": "too few cases"}
        assert out["selection_rate_gap"]["gap"] == 0.01 and out["true_positive_rate_gap"]["gap"] == 0.01

    def test_one_comparable_group_has_no_gap(self):
        out = tr.parity_gaps([_row("a", 60, 0.30, 0.70), _row("b", 5, 0.1, 0.2)])
        assert out["selection_rate_gap"] is None and out["true_positive_rate_gap"] is None

    def test_suppressed_race_group_with_no_counts_is_too_few_cases(self):
        out = tr.parity_gaps([{"group": "x", "n": None, "positives": None, "flagged_rate": None, "recall": None}])
        assert out["groups"][0]["note"] == "too few cases"


def _frame(n=600, seed=0):
    """Two age bands: the model flags the older band far more often at the same threshold."""
    rng = np.random.default_rng(seed)
    rows = []
    for age, shift in ((30, 0.0), (70, 0.3)):
        y = (rng.random(n) < 0.3).astype(int)
        p = np.clip(rng.random(n) * 0.5 + 0.3 * y + shift, 0, 1)
        rows.append(pd.DataFrame({"age": age, "gender_m": rng.integers(0, 2, n), "y": y, "p": p}))
    return pd.concat(rows, ignore_index=True)


class TestInTheAudit:
    def test_every_dimension_has_parity_and_flags_are_in_words(self):
        df = _frame()
        audit = tr.bias_audit(df, df.y, df.p, 0.5)
        age = audit["dimensions"]["age_band"]["parity"]
        assert {g["group"] for g in age["groups"]} == {"under 45", "65 to 79"}
        assert age["selection_rate_gap"]["flagged"] is True and age["selection_rate_gap"]["highest"] == "65 to 79"
        assert "parity" in audit["dimensions"]["gender"]
        assert any(f.startswith("age_band: selection rate gap ") and f.endswith("is above 0.05")
                   for f in audit["parity_flags"])

    def test_the_archetype_has_no_parity_block(self):
        df = _frame().assign(adherence_archetype="good")
        audit = tr.bias_audit(df, df.y, df.p, 0.5)
        assert "parity" not in audit["dimensions"]["adherence_archetype"]
        assert not any(f.startswith("adherence_archetype") for f in audit["parity_flags"])

    def test_rates_match_the_existing_group_rows(self):
        df = _frame()
        dim = tr.bias_audit(df, df.y, df.p, 0.5)["dimensions"]["age_band"]
        for g, r in zip(dim["groups"], dim["parity"]["groups"], strict=True):
            assert r["selection_rate"] == g["flagged_rate"] and r["true_positive_rate"] == g["recall"]

    def test_existing_fields_are_unchanged(self):
        df = _frame()
        audit = tr.bias_audit(df, df.y, df.p, 0.5)
        dim = audit["dimensions"]["age_band"]
        report = tr.fairness_by_group(tr.demographic_groups(df)["age_band"], df.y, df.p, 0.5, by="age_band")
        assert dim["groups"][0]["roc_auc"] == report["groups"][0]["roc_auc"]
        assert {"pairs", "flagged", "too_small", "groups", "by", "threshold"} <= set(dim)
        assert audit["review_needed"] is False      # AUC is similar; a parity gap alone does not change it
        assert audit["review_flags"] == []

    def test_race_parity_keeps_small_cell_suppression(self):
        rng = np.random.default_rng(4)
        n = 300
        df = pd.DataFrame({"race": ["white"] * n + ["other"] * 7, "y": list((rng.random(n) < 0.3).astype(int)) + [1] * 7,
                           "p": list(rng.random(n)) + [0.9] * 7})
        race = tr.bias_audit(df, df.y, df.p, 0.5)["dimensions"]["race"]
        other = next(g for g in race["parity"]["groups"] if g["group"] == "other")
        assert other["selection_rate"] is None and other["note"] == "too few cases"
