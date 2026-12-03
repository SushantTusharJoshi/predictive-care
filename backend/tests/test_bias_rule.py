"""The promotion gate's bias rule setting: today's pair rule stays the default, the softer max_gap_interval rule is
opt-in (PROMOTION_BIAS_RULE) and blocks only when the whole interval of the widening is above BIAS_GAP_WIDENING."""
import numpy as np
import pytest

from app.ml import retrain
from tests.test_override_labels import _Fixed, _gate_frame, _score


def _gate(cand, cur, test, **kw):
    return retrain.promotion_gate({"er_visit_30d": {"model": _Fixed(cand)}},
                                  {"er_visit_30d": {"model": _Fixed(cur)}}, test, set(), **kw)


class TestRuleSetting:
    def test_unset_or_unknown_means_todays_pair_rule(self):
        assert retrain.bias_rule({}) == "pair"
        assert retrain.bias_rule({"PROMOTION_BIAS_RULE": ""}) == "pair"
        assert retrain.bias_rule({"PROMOTION_BIAS_RULE": "max_gap"}) == "pair"          # a typo keeps today's rule
        assert retrain.bias_rule({"PROMOTION_BIAS_RULE": " Max_Gap_Interval "}) == "max_gap_interval"

    def test_the_gate_reads_the_setting_only_when_no_rule_is_passed(self, monkeypatch):
        test, y, noise = _gate_frame()
        p = _score(y, noise, 1.0)
        monkeypatch.delenv("PROMOTION_BIAS_RULE", raising=False)
        assert _gate(p, p, test)["bias_rule"] == "pair"
        monkeypatch.setenv("PROMOTION_BIAS_RULE", "max_gap_interval")
        assert _gate(p, p, test, rounds=20)["bias_rule"] == "max_gap_interval"
        assert _gate(p, p, test, rule="pair")["bias_rule"] == "pair"
        with pytest.raises(ValueError):
            _gate(p, p, test, rule="Pair")                                          # explicit and unknown: refused


class TestMaxGapInterval:
    def test_a_large_clear_widening_still_blocks(self):
        test, y, noise = _gate_frame()
        noisy = _score(y, noise, 1.0)
        cand = np.where(test.gender_m == 1, _score(y, noise, 4.0), noisy)        # much sharper for men only
        gate = _gate(cand, noisy, test, rule="max_gap_interval", rounds=100)
        w = gate["targets"]["er_visit_30d"]["max_gap_by_dimension"]["gender"]
        assert w["widened_by_95"][0] > retrain.BIAS_GAP_WIDENING
        assert gate["promote"] is False and any("gender largest AUC gap" in r for r in gate["reasons"])

    def test_a_small_noisy_widening_blocks_today_but_not_softer(self):
        """A widening just over 0.01 on the point estimate, with an interval that includes 0.01."""
        test, y, noise = _gate_frame(n=1500, seed=5)
        cur = _score(y, noise, 1.0)
        cand = np.where(test.gender_m == 1, _score(y, noise, 1.08), cur)
        today = _gate(cand, cur, test, rule="pair")
        soft = _gate(cand, cur, test, rule="max_gap_interval", rounds=200)
        w = soft["targets"]["er_visit_30d"]["max_gap_by_dimension"]["gender"]
        assert today["promote"] is False and today["targets"]["er_visit_30d"]["bias_widened"]
        assert w["widened_by"] > retrain.BIAS_GAP_WIDENING and w["widened_by_95"][0] <= retrain.BIAS_GAP_WIDENING
        assert soft["promote"] is True, soft["reasons"]

    def test_the_auc_check_is_the_same_under_both_rules(self):
        test, y, noise = _gate_frame()
        worse, cur = _score(y, noise, 0.8), _score(y, noise, 1.0)
        for rule in retrain.BIAS_RULES:
            gate = _gate(worse, cur, test, rule=rule, rounds=20)
            assert gate["promote"] is False and "below the current model's" in gate["reasons"][0]

    def test_seeded_and_paired(self):
        test, y, noise = _gate_frame()
        cur, cand = _score(y, noise, 1.0), _score(y, noise, 1.3)
        stable, _ = retrain._group_aucs(test, y, cand)
        a = retrain.max_gap_widening(test, y, cand, cur, stable, rounds=30)
        assert a == retrain.max_gap_widening(test, y, cand, cur, stable, rounds=30)
        same = retrain.max_gap_widening(test, y, cur, cur, stable, rounds=30)
        assert all(d["widened_by"] == 0 and d["widened_by_95"] == [0.0, 0.0] for d in same.values())

    def test_a_group_that_loses_a_class_is_skipped(self):
        y = np.array([0, 1, 0, 1, 0, 1])
        p = np.array([0.1, 0.9, 0.2, 0.6, 0.7, 0.3])
        masks = {"a": np.array([1, 1, 0, 0, 0, 0], bool), "b": np.array([0, 0, 1, 1, 0, 0], bool),
                 "c": np.array([0, 0, 0, 0, 1, 1], bool)}
        assert retrain._max_gap(y, p, masks) == 1.0                              # AUCs 1, 1 and 0
        w = np.array([1, 1, 1, 1, 1, 0])                                         # group c keeps only a negative
        assert retrain._max_gap(y, p, masks, w) == 0.0
        w = np.array([1, 1, 0, 1, 1, 0])                                         # only group a has both classes
        assert retrain._max_gap(y, p, masks, w) is None

    def test_a_dimension_with_one_stable_group_is_not_compared(self):
        test, y, noise = _gate_frame()
        p = _score(y, noise, 1.0)
        stable = {("gender", "M"): 0.7}
        assert retrain.max_gap_widening(test, y, p, p, stable, rounds=5) == {}
