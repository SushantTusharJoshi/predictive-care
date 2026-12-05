"""The soft bias rule's fallback also covers a dimension with exactly one group at PROMOTION_BIAS_MIN_POSITIVES (owner,
2026-12-05). With one judged group the soft rule has no gap to compare, so that dimension goes to the pair rule, the
same as a dimension with no group at the minimum. The shape is ER gender in the PR #142 run: not M with 34 test
positives, M with 24 (both stable for the pair rule at 20 positives and 20 negatives). The live default, `pair`,
gives the same bytes it gave on main before this change."""
import hashlib
import json

import numpy as np
import pandas as pd
import pytest

from app.ml import retrain
from tests.test_override_labels import _Fixed, _gate_frame, _score

SOFT = "max_gap_interval"


@pytest.fixture(autouse=True)
def _no_shell_settings(monkeypatch):
    for name in ("PROMOTION_BIAS_RULE", "PROMOTION_BIAS_POINT_CAP", "PROMOTION_BIAS_MIN_POSITIVES"):
        monkeypatch.delenv(name, raising=False)


def _gate(cand, cur, test, **kw):
    return retrain.promotion_gate({"er_visit_30d": {"model": _Fixed(cand)}},
                                  {"er_visit_30d": {"model": _Fixed(cur)}}, test, set(), **kw)


def _er_gender_frame():
    """2,000 test rows, 58 positives: 980 men with 24, 1,020 others with 34 (the PR #142 ER gender shape)."""
    rng = np.random.default_rng(142)
    n, men = 2000, 980
    gender = np.zeros(n, int)
    gender[:men] = 1
    y = np.zeros(n, int)
    y[:24] = 1
    y[men:men + 34] = 1
    test = pd.DataFrame({"row": np.arange(n), "gender_m": gender, "age": rng.integers(18, 90, n), "er_visit_30d": y})
    return test, y, rng.normal(0, 1, n)


def _sharper_for_men(test, y, noise, signal=4.0):
    cur = _score(y, noise, 1.0)
    return np.where(test.gender_m == 1, _score(y, noise, signal), cur), cur


def test_the_frame_has_the_er_gender_shape():
    test, y, _ = _er_gender_frame()
    assert retrain._group_positives(test, y)[("gender", "M")] == 24
    assert retrain._group_positives(test, y)[("gender", "not M (female or not recorded)")] == 34


def test_one_group_at_the_minimum_falls_back_to_the_pair_rule_and_blocks_a_wider_gap():
    test, y, noise = _er_gender_frame()
    cand, cur = _sharper_for_men(test, y, noise)
    gate = _gate(cand, cur, test, rule=SOFT, rounds=20)
    entry = gate["targets"]["er_visit_30d"]
    assert entry["candidate_roc_auc"] > entry["current_roc_auc"]           # only the bias check can block
    assert "gender" in entry["pair_fallback"] and "gender" not in entry["max_gap_by_dimension"]
    assert "gender: only one group with at least 30 test positives, so the pair rule judged it" in entry["not_judged"]
    assert gate["promote"] is False
    hit = [b for b in entry["bias_widened"] if b["dimension"] == "gender"]
    assert hit and hit[0]["blocked_by"] == ["pair_fallback"]
    assert hit[0]["groups"] == ["M", "not M (female or not recorded)"]
    assert hit[0]["widened_by"] > retrain.BIAS_GAP_WIDENING
    assert any(r.startswith("er_visit_30d: gender AUC gap M vs not M") and "pair rule, as only one gender group has "
               "at least 30 test positives" in r for r in gate["reasons"])
    assert "fewer than two groups of at least 30 test positives falls back to the pair rule" in gate["rule"]


def test_the_same_model_and_a_tiny_widening_pass_the_fallback():
    test, y, noise = _er_gender_frame()
    cur = _score(y, noise, 1.0)
    same = _gate(cur, cur, test, rule=SOFT, rounds=20)
    assert same["promote"] is True, same["reasons"]
    assert "gender" in same["targets"]["er_visit_30d"]["pair_fallback"]
    tiny, cur = _sharper_for_men(test, y, noise, signal=1.01)
    gaps = _gate(tiny, cur, test)["targets"]["er_visit_30d"]["max_gap_widening"]
    assert gaps is not None and gaps <= retrain.BIAS_GAP_WIDENING
    assert _gate(tiny, cur, test, rule=SOFT, rounds=20)["promote"] is True


def test_the_fallback_judges_gender_exactly_as_the_pair_rule_does():
    test, y, noise = _er_gender_frame()
    cand, cur = _sharper_for_men(test, y, noise)
    pair = [b for b in _gate(cand, cur, test)["targets"]["er_visit_30d"]["bias_widened"] if b["dimension"] == "gender"]
    soft = [b for b in _gate(cand, cur, test, rule=SOFT, rounds=20)["targets"]["er_visit_30d"]["bias_widened"]
            if b["dimension"] == "gender"]
    assert [{k: v for k, v in b.items() if k != "blocked_by"} for b in soft] == pair


def test_two_groups_at_the_minimum_keep_the_soft_rule():
    test, y, noise = _gate_frame()                       # about 600 positives per gender group
    cand, cur = _sharper_for_men(test, y, noise)
    entry = _gate(cand, cur, test, rule=SOFT, rounds=20)["targets"]["er_visit_30d"]
    assert entry["pair_fallback"] == [] and "gender" in entry["max_gap_by_dimension"]
    assert all(b["blocked_by"] != ["pair_fallback"] for b in entry["bias_widened"])


def test_a_lower_minimum_judges_gender_with_the_soft_rule_again():
    test, y, noise = _er_gender_frame()
    cand, cur = _sharper_for_men(test, y, noise)
    entry = _gate(cand, cur, test, rule=SOFT, rounds=20, min_positives=20)["targets"]["er_visit_30d"]
    assert "gender" not in entry["pair_fallback"] and "gender" in entry["max_gap_by_dimension"]


# sha256 of json.dumps(promotion_gate(...), sort_keys=True) under the live `pair` rule on _er_gender_frame, recorded
# from main (012b27f) before this change: the candidate sharper for men, then the same model
PAIR_ON_MAIN = ["c94d7cd7a4db47cc4a346a1fd46a4c5145462fe2cd44475916645fc7654c9020",
                "c0563d5ed0d45cfaaaecda1352a5b0bad77a6ef7c7b8dd526371c3ad3a7f08a4"]


@pytest.mark.parametrize("settings", [{}, {"PROMOTION_BIAS_RULE": "pair"}, {"PROMOTION_BIAS_RULE": "typo"},
                                      {"PROMOTION_BIAS_MIN_POSITIVES": "20", "PROMOTION_BIAS_POINT_CAP": "0.5"}])
def test_the_live_default_pair_output_is_byte_identical_on_the_er_gender_shape(monkeypatch, settings):
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    test, y, noise = _er_gender_frame()
    cand, cur = _sharper_for_men(test, y, noise)
    got = [hashlib.sha256(json.dumps(_gate(c, cur, test), sort_keys=True).encode()).hexdigest() for c in (cand, cur)]
    assert got == PAIR_ON_MAIN


def test_a_group_at_the_minimum_without_20_negatives_does_not_count_toward_the_two():
    """Men: 45 rows, 40 positives (5 negatives, too few for an AUC); others: 1,000 rows, 60 positives. Two groups
    reach 30 positives, but the soft rule can compare only one, so gender falls back instead of going unjudged."""
    rng = np.random.default_rng(21)
    n, men = 1045, 45
    gender = np.zeros(n, int)
    gender[:men] = 1
    y = np.zeros(n, int)
    y[:40] = 1
    y[men:men + 60] = 1
    test = pd.DataFrame({"row": np.arange(n), "gender_m": gender, "age": rng.integers(18, 90, n), "er_visit_30d": y})
    p = _score(y, rng.normal(0, 1, n), 1.0)
    entry = _gate(p, p, test, rule=SOFT, rounds=10)["targets"]["er_visit_30d"]
    assert "gender" in entry["pair_fallback"] and "gender" not in entry["max_gap_by_dimension"]
    assert "gender: M has at least 30 test positives but fewer than 20 negatives, so this rule does not count it" in \
        entry["not_judged"]
    assert any(x.startswith("gender: only one group") and x.endswith("so neither rule judged it")
               for x in entry["not_judged"])
