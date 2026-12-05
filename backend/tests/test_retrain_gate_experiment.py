"""scripts/retrain_candidates_experiment.py gate: the two rules it applies (the live `pair` default, and the soft rule
with the 0.03 point cap, the 30-positive minimum and the not-judged fallback, passed explicitly so a shell setting
cannot change them), the bundles it judges, and its decisions through the real promotion gate."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import retrain_candidates_experiment as rc  # noqa: E402

from app.ml import retrain  # noqa: E402
from app.ml import train as tr  # noqa: E402


def test_the_two_rules_and_the_bundles():
    assert rc.GATE_RULES == {"pair (live default)": {"rule": "pair"},
                             "soft + cap + minimum + fallback": {"rule": "max_gap_interval", "point_cap": 0.03,
                                                                 "min_positives": 30}}
    assert retrain.BIAS_RULES[0] == "pair"                     # the live default is untouched
    assert (retrain.BIAS_POINT_CAP, retrain.BIAS_MIN_POSITIVES) == (0.03, 30)
    assert rc.GATE_SETS["all"] == rc.GATE_SETS["prior"] == (*rc.ALGORITHMS, "selected")
    assert rc.GATE_SETS["live"] == ("stacked",)
    assert rc.TARGET_GROUPS == {"live targets": tr.TARGETS, "7 and 14-day targets": rc.hz.CANDIDATE_TARGETS}


@pytest.fixture(scope="module")
def models():
    df, _ = tr.load_memory(n=3000, seed=9)
    df[tr.FEATURE_COLS] = df[tr.FEATURE_COLS].astype(float)
    train, cal, test = tr.time_split(df)
    current, worse = {}, {}
    for t in tr.TARGETS:
        m, _ = tr.train_target(t, train, cal, test)
        current[t] = {"model": m}
        # a much weaker candidate: logistic regression on two inputs only
        cols = ["gender_m", "bmi"]
        weak = tr.fit_candidates(train[cols], train[t].astype(int))["logreg"]
        worse[t] = {"model": weak}
    return current, worse, test


def test_the_current_model_against_itself_promotes_under_both_rules(models, monkeypatch):
    current, _, test = models
    monkeypatch.setenv("PROMOTION_BIAS_RULE", "max_gap_interval")    # ignored: the rules are passed explicitly
    monkeypatch.setenv("PROMOTION_BIAS_POINT_CAP", "0.0001")
    d = rc.gate_decisions(current, current, test, rounds=20)
    assert list(d) == ["live targets", "7 and 14-day targets"]
    for rule in rc.GATE_RULES:
        assert d["live targets"][rule]["promote"] is True
        assert d["live targets"][rule]["auc_blocks"] == [] and d["live targets"][rule]["bias_blocks"] == []
    assert "max_gap_by_dimension" in d["live targets"]["soft + cap + minimum + fallback"]["per_target"]["care_need_90d"]
    # no 7 or 14-day model on either side here: nothing to compare, so the gate has nothing to protect
    assert d["7 and 14-day targets"]["pair (live default)"]["promote"] is True


def test_a_weaker_candidate_is_blocked_by_the_auc_check_under_both_rules(models):
    current, worse, test = models
    d = rc.gate_decisions(worse, current, test, rounds=20)
    for rule in rc.GATE_RULES:
        assert d["live targets"][rule]["promote"] is False
        assert any("below the current model's" in r for r in d["live targets"][rule]["auc_blocks"])
