"""The softer bias rule's two limits (PROMOTION_BIAS_RULE=max_gap_interval, app/ml/retrain.py): it also blocks when
the point widening is above PROMOTION_BIAS_POINT_CAP (default 0.03), and it leaves out groups with fewer than
PROMOTION_BIAS_MIN_POSITIVES test positives (default 30), listing them as too small to judge. Today's `pair` rule,
the default, reads neither setting and gives byte-for-byte the output it gave before these limits existed."""
import json

import numpy as np
import pandas as pd
import pytest

from app.ml import retrain
from tests.test_override_labels import _Fixed, _gate_frame, _score

SOFT = "max_gap_interval"


def _gate(cand, cur, test, **kw):
    return retrain.promotion_gate({"er_visit_30d": {"model": _Fixed(cand)}},
                                  {"er_visit_30d": {"model": _Fixed(cur)}}, test, set(), **kw)


@pytest.fixture(autouse=True)
def _no_shell_settings(monkeypatch):
    for name in ("PROMOTION_BIAS_RULE", "PROMOTION_BIAS_POINT_CAP", "PROMOTION_BIAS_MIN_POSITIVES"):
        monkeypatch.delenv(name, raising=False)


class TestSettings:
    def test_defaults_and_typos_keep_the_defaults(self):
        assert retrain.bias_point_cap({}) == retrain.BIAS_POINT_CAP == 0.03
        assert retrain.bias_min_positives({}) == retrain.BIAS_MIN_POSITIVES == 30
        for bad in ("", "abc", "0", "-0.1", "nan", "inf"):
            assert retrain.bias_point_cap({"PROMOTION_BIAS_POINT_CAP": bad}) == 0.03, bad
        for bad in ("", "x", "0", "-5", "2.5"):
            assert retrain.bias_min_positives({"PROMOTION_BIAS_MIN_POSITIVES": bad}) == 30, bad
        assert retrain.bias_point_cap({"PROMOTION_BIAS_POINT_CAP": " 0.05 "}) == 0.05
        assert retrain.bias_min_positives({"PROMOTION_BIAS_MIN_POSITIVES": "40"}) == 40

    def test_the_soft_rule_reads_them_and_reports_them(self, monkeypatch):
        test, y, noise = _gate_frame()
        p = _score(y, noise, 1.0)
        gate = _gate(p, p, test, rule=SOFT, rounds=10)
        assert (gate["bias_point_cap"], gate["bias_min_positives"]) == (0.03, 30)
        assert "at least 30 test positives" in gate["rule"] and "above 0.03" in gate["rule"]
        monkeypatch.setenv("PROMOTION_BIAS_POINT_CAP", "0.05")
        monkeypatch.setenv("PROMOTION_BIAS_MIN_POSITIVES", "40")
        gate = _gate(p, p, test, rule=SOFT, rounds=10)
        assert (gate["bias_point_cap"], gate["bias_min_positives"]) == (0.05, 40)


    def test_explicit_values_are_checked_like_the_settings(self):
        test, y, noise = _gate_frame()
        p = _score(y, noise, 1.0)
        for kw in ({"point_cap": 0}, {"point_cap": -0.1}, {"min_positives": 0}, {"min_positives": 2.5}):
            with pytest.raises(ValueError):
                _gate(p, p, test, rule=SOFT, rounds=5, **kw)


class TestPointCap:
    def test_a_widening_above_the_cap_blocks_even_when_its_interval_reaches_below_001(self):
        """The same small noisy widening that passes the soft rule at the default cap: above a lower cap it blocks."""
        test, y, noise = _gate_frame(n=1500, seed=5)
        cur = _score(y, noise, 1.0)
        cand = np.where(test.gender_m == 1, _score(y, noise, 1.08), cur)
        passes = _gate(cand, cur, test, rule=SOFT, rounds=200)
        w = passes["targets"]["er_visit_30d"]["max_gap_by_dimension"]["gender"]
        assert retrain.BIAS_GAP_WIDENING < w["widened_by"] < 0.03 and w["widened_by_95"][0] <= retrain.BIAS_GAP_WIDENING
        assert passes["promote"] is True, passes["reasons"]

        cap = round(w["widened_by"] - 0.001, 4)
        blocked = _gate(cand, cur, test, rule=SOFT, rounds=200, point_cap=cap)
        hit = blocked["targets"]["er_visit_30d"]["bias_widened"]
        assert blocked["promote"] is False and [b["blocked_by"] for b in hit] == [["point_cap"]]
        assert any(f"above the point cap {cap}" in r and "gender largest AUC gap" in r for r in blocked["reasons"])

    def test_a_widening_at_or_under_the_cap_does_not_block(self):
        test, y, noise = _gate_frame(n=1500, seed=5)
        cur = _score(y, noise, 1.0)
        cand = np.where(test.gender_m == 1, _score(y, noise, 1.08), cur)
        w = _gate(cand, cur, test, rule=SOFT, rounds=50)["targets"]["er_visit_30d"]["max_gap_by_dimension"]["gender"]
        assert _gate(cand, cur, test, rule=SOFT, rounds=50, point_cap=w["widened_by"])["promote"] is True

    def test_a_large_clear_widening_names_both_reasons(self):
        test, y, noise = _gate_frame()
        cur = _score(y, noise, 1.0)
        cand = np.where(test.gender_m == 1, _score(y, noise, 4.0), cur)
        gate = _gate(cand, cur, test, rule=SOFT, rounds=100)
        hit = gate["targets"]["er_visit_30d"]["bias_widened"]
        assert gate["promote"] is False and hit[0]["dimension"] == "gender"
        assert hit[0]["blocked_by"] == ["interval", "point_cap"]
        assert "wholly above 0.01, and above the point cap 0.03" in gate["reasons"][0]


def _small_group_frame():
    """90 men with 26 positives (stable for an AUC at 20 and 20, under the minimum of 30), 3,910 others."""
    rng = np.random.default_rng(11)
    n, men = 4000, 90
    gender = np.zeros(n, int)
    gender[:men] = 1
    y = (rng.random(n) < 0.3).astype(int)
    y[:men] = 0
    y[:26] = 1
    test = pd.DataFrame({"row": np.arange(n), "gender_m": gender, "age": rng.integers(18, 90, n), "er_visit_30d": y})
    return test, y, rng.normal(0, 1, n)


class TestMinimumPositives:
    def test_a_group_under_the_minimum_is_left_out_and_listed(self):
        test, y, noise = _small_group_frame()
        cur = _score(y, noise, 1.0)
        cand = np.where(test.gender_m == 1, _score(y, noise, 4.0), cur)        # much sharper for the small group
        gate = _gate(cand, cur, test, rule=SOFT, rounds=50)
        entry = gate["targets"]["er_visit_30d"]
        assert entry["too_small_to_judge"] == ["gender: M (26 positives, fewer than 30)"]
        assert "gender" not in entry["max_gap_by_dimension"]                   # one judged group left: not compared
        assert "age_band" in entry["max_gap_by_dimension"]
        # owner, 2026-12-05: with one judged group left, gender falls back to the pair rule, which blocks this
        # candidate (it used to promote here, unjudged)
        assert gate["promote"] is False
        assert [(b["dimension"], b["blocked_by"]) for b in entry["bias_widened"]] == [("gender", ["pair_fallback"])]

    def test_with_a_lower_minimum_the_same_group_is_judged_and_blocks(self):
        test, y, noise = _small_group_frame()
        cur = _score(y, noise, 1.0)
        cand = np.where(test.gender_m == 1, _score(y, noise, 4.0), cur)
        gate = _gate(cand, cur, test, rule=SOFT, rounds=50, min_positives=20)
        entry = gate["targets"]["er_visit_30d"]
        assert gate["promote"] is False and entry["too_small_to_judge"] == []
        assert [b["dimension"] for b in entry["bias_widened"]] == ["gender"]

    def test_todays_rule_still_judges_that_group(self):
        """The minimum belongs to the soft rule only: the pair rule compares every stable group, as before."""
        test, y, noise = _small_group_frame()
        cur = _score(y, noise, 1.0)
        cand = np.where(test.gender_m == 1, _score(y, noise, 4.0), cur)
        gate = _gate(cand, cur, test)
        assert gate["bias_rule"] == "pair" and gate["promote"] is False
        assert "too_small_to_judge" not in gate["targets"]["er_visit_30d"]


# promotion_gate's output under today's rule, recorded from main before the soft rule's limits were added
# (json.dumps(..., sort_keys=True) on _gate_frame(): the same model, a candidate much sharper for men, a worse one)
TODAY = {
    "same": (
        '{"applied": true, "bias_rule": "pair", "decided_on": "the candidate\'s test slice: the promote decisi'
        'on read it, so for a promoted model the test metrics also took part in choosing it and are no longer'
        ' an untouched estimate", "override_targets": [], "promote": true, "reasons": [], "rule": "targets tr'
        "ained with override labels: test ROC-AUC above the current model's; other targets: not below it; no "
        'bias-audit group pair\'s AUC gap wider by more than 0.01", "slice": "test (observed outcomes, no over'
        'ride rows)", "targets": {"er_visit_30d": {"bias_widened": [], "candidate_roc_auc": 0.7424, "current_'
        'roc_auc": 0.7424, "groups_too_small": [], "max_gap_widening": 0.0, "n": 4000, "positives": 1198, "tr'
        'ained_with_override_labels": false}}}'
    ),
    "sharper_for_men": (
        '{"applied": true, "bias_rule": "pair", "decided_on": "the candidate\'s test slice: the promote decisi'
        'on read it, so for a promoted model the test metrics also took part in choosing it and are no longer'
        ' an untouched estimate", "override_targets": [], "promote": false, "reasons": ["er_visit_30d: gender'
        ' AUC gap M vs not M (female or not recorded) widens from 0.0168 to 0.2630 (by 0.24619, more than 0.0'
        '1)"], "rule": "targets trained with override labels: test ROC-AUC above the current model\'s; other t'
        'argets: not below it; no bias-audit group pair\'s AUC gap wider by more than 0.01", "slice": "test (o'
        'bserved outcomes, no override rows)", "targets": {"er_visit_30d": {"bias_widened": [{"candidate_gap"'
        ': 0.26298, "current_gap": 0.016793, "dimension": "gender", "groups": ["M", "not M (female or not rec'
        'orded)"], "widened_by": 0.246188}], "candidate_roc_auc": 0.9087, "current_roc_auc": 0.7424, "groups_'
        'too_small": [], "max_gap_widening": 0.246188, "n": 4000, "positives": 1198, "trained_with_override_l'
        'abels": false}}}'
    ),
    "worse": (
        '{"applied": true, "bias_rule": "pair", "decided_on": "the candidate\'s test slice: the promote decisi'
        'on read it, so for a promoted model the test metrics also took part in choosing it and are no longer'
        ' an untouched estimate", "override_targets": [], "promote": false, "reasons": ["er_visit_30d: test R'
        'OC-AUC 0.6947 is below the current model\'s 0.7424"], "rule": "targets trained with override labels: '
        "test ROC-AUC above the current model's; other targets: not below it; no bias-audit group pair's AUC "
        'gap wider by more than 0.01", "slice": "test (observed outcomes, no override rows)", "targets": {"er'
        '_visit_30d": {"bias_widened": [], "candidate_roc_auc": 0.6947, "current_roc_auc": 0.7424, "groups_to'
        'o_small": [], "max_gap_widening": 0.004758, "n": 4000, "positives": 1198, "trained_with_override_lab'
        'els": false}}}'
    ),
}


class TestDefaultPathUnchanged:
    @pytest.mark.parametrize("settings", [{}, {"PROMOTION_BIAS_POINT_CAP": "0.0001",
                                                 "PROMOTION_BIAS_MIN_POSITIVES": "100000"}])
    def test_unset_rule_gives_todays_output_byte_for_byte(self, monkeypatch, settings):
        for name, value in settings.items():
            monkeypatch.setenv(name, value)
        test, y, noise = _gate_frame()
        cur = _score(y, noise, 1.0)
        cases = {"same": cur, "sharper_for_men": np.where(test.gender_m == 1, _score(y, noise, 4.0), cur),
                  "worse": _score(y, noise, 0.8)}
        for name, cand in cases.items():
            assert json.dumps(_gate(cand, cur, test), sort_keys=True) == TODAY[name], name
            assert json.dumps(_gate(cand, cur, test, rule="pair"), sort_keys=True) == TODAY[name], name
