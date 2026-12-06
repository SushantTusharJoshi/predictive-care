"""The softer bias rule (PROMOTION_BIAS_RULE=max_gap_interval) with its group minimum: a dimension in which no group
has PROMOTION_BIAS_MIN_POSITIVES test positives is reported as not judged, and that dimension falls back to today's
pair rule instead of going unchecked (owner, 2026-12-04). Dimensions with a group at or above the minimum keep the
soft rule. Today's default, `pair`, is unchanged byte for byte (TestDefaultPathUnchanged in test_bias_rule_limits.py)."""
import numpy as np
import pandas as pd
import pytest

from app.ml import retrain
from tests.test_override_labels import _Fixed, _score

SOFT = "max_gap_interval"


@pytest.fixture(autouse=True)
def _no_shell_settings(monkeypatch):
    for name in ("PROMOTION_BIAS_RULE", "PROMOTION_BIAS_POINT_CAP", "PROMOTION_BIAS_MIN_POSITIVES"):
        monkeypatch.delenv(name, raising=False)


def _gate(cand, cur, test, **kw):
    return retrain.promotion_gate({"er_visit_30d": {"model": _Fixed(cand)}},
                                  {"er_visit_30d": {"model": _Fixed(cur)}}, test, set(), **kw)


def _thin_frame():
    """600 rows, 53 positives: 100 men with 25 and 500 others with 28. Both gender groups are stable for an AUC
    (20 positives and 20 negatives each) but under the minimum of 30, and so is every age band."""
    rng = np.random.default_rng(7)
    n, men = 600, 100
    gender = np.zeros(n, int)
    gender[:men] = 1
    y = np.zeros(n, int)
    y[:25] = 1
    y[men:men + 28] = 1
    test = pd.DataFrame({"row": np.arange(n), "gender_m": gender, "age": rng.integers(18, 90, n), "er_visit_30d": y})
    return test, y, rng.normal(0, 1, n)


def _sharper_for_men(test, y, noise):
    cur = _score(y, noise, 1.0)
    return np.where(test.gender_m == 1, _score(y, noise, 4.0), cur), cur


def test_a_dimension_with_no_group_at_the_minimum_falls_back_to_the_pair_rule_and_blocks():
    test, y, noise = _thin_frame()
    cand, cur = _sharper_for_men(test, y, noise)
    gate = _gate(cand, cur, test, rule=SOFT, rounds=20)
    entry = gate["targets"]["er_visit_30d"]
    assert entry["candidate_roc_auc"] > entry["current_roc_auc"]          # only the bias check can block
    assert entry["pair_fallback"] == ["age_band", "gender"]
    assert "gender: no group with at least 30 test positives, so the pair rule judged it" in entry["not_judged"]
    assert "gender" not in entry["max_gap_by_dimension"]
    assert gate["promote"] is False
    hit = [b for b in entry["bias_widened"] if b["dimension"] == "gender"]
    assert hit and hit[0]["blocked_by"] == ["pair_fallback"] and hit[0]["groups"] == ["M", "not M (female or not recorded)"]
    assert hit[0]["widened_by"] > retrain.BIAS_GAP_WIDENING
    assert any(r.startswith("er_visit_30d: gender AUC gap M vs not M") and "pair rule, as no gender group has at "
               "least 30 test positives" in r for r in gate["reasons"])
    assert "falls back to the pair rule" in gate["rule"]


def test_the_same_model_passes_the_fallback():
    test, y, noise = _thin_frame()
    cur = _score(y, noise, 1.0)
    gate = _gate(cur, cur, test, rule=SOFT, rounds=20)
    entry = gate["targets"]["er_visit_30d"]
    assert gate["promote"] is True, gate["reasons"]
    assert entry["pair_fallback"] == ["age_band", "gender"] and entry["bias_widened"] == []


def test_a_lower_minimum_judges_the_dimension_with_the_soft_rule_again():
    test, y, noise = _thin_frame()
    cand, cur = _sharper_for_men(test, y, noise)
    entry = _gate(cand, cur, test, rule=SOFT, rounds=20, min_positives=20)["targets"]["er_visit_30d"]
    assert "gender" not in entry["pair_fallback"] and "gender" in entry["max_gap_by_dimension"]
    assert all("pair_fallback" not in b["blocked_by"] for b in entry["bias_widened"] if b["dimension"] == "gender")


def test_a_dimension_with_one_group_at_the_minimum_falls_back_too():
    """Gender here has one group at the minimum (others) and one under it (26 men). Until 2026-12-05 it kept the soft
    rule, which had no gap to compare there; the owner then extended the fallback to this case
    (test_bias_rule_one_group.py), so the pair rule judges it. Age band, with every band at the minimum, keeps the
    soft rule."""
    from tests.test_bias_rule_limits import _small_group_frame

    test, y, noise = _small_group_frame()
    cur = _score(y, noise, 1.0)
    cand = np.where(test.gender_m == 1, _score(y, noise, 4.0), cur)
    entry = _gate(cand, cur, test, rule=SOFT, rounds=20)["targets"]["er_visit_30d"]
    assert entry["pair_fallback"] == ["gender"]
    assert "gender: only one group with at least 30 test positives, so the pair rule judged it" in entry["not_judged"]
    assert not any(n.startswith("age_band:") for n in entry["not_judged"])


def test_a_dimension_with_one_group_at_the_minimum_is_named_as_not_compared():
    from tests.test_bias_rule_limits import _small_group_frame

    test, y, noise = _small_group_frame()
    cur = _score(y, noise, 1.0)
    entry = _gate(cur, cur, test, rule=SOFT, rounds=20)["targets"]["er_visit_30d"]
    gender = [x for x in entry["not_judged"] if x.startswith("gender:")]
    assert gender == ["gender: only one group with at least 30 test positives, so the pair rule judged it"]


def test_a_fallback_dimension_without_a_stable_pair_says_neither_rule_judged_it():
    """300 rows: 10 positives among 100 men and 12 among 200 others; no group is stable for an AUC (20 and 20)."""
    rng = np.random.default_rng(9)
    n = 300
    gender = np.zeros(n, int)
    gender[:100] = 1
    y = np.zeros(n, int)
    y[:10] = 1
    y[100:112] = 1
    test = pd.DataFrame({"row": np.arange(n), "gender_m": gender, "age": rng.integers(18, 90, n), "er_visit_30d": y})
    cur = _score(y, rng.normal(0, 1, n), 1.0)
    entry = _gate(cur, cur, test, rule=SOFT, rounds=10)["targets"]["er_visit_30d"]
    assert "gender" in entry["pair_fallback"]
    note = next(x for x in entry["not_judged"] if x.startswith("gender:"))
    assert note.endswith("so neither rule judged it") and "20 positives and 20 negatives" in note


def test_the_pair_rule_has_no_fallback_fields():
    test, y, noise = _thin_frame()
    cand, cur = _sharper_for_men(test, y, noise)
    entry = _gate(cand, cur, test)["targets"]["er_visit_30d"]
    assert "pair_fallback" not in entry and "not_judged" not in entry
    assert all("blocked_by" not in b for b in entry["bias_widened"])


# sha256 of json.dumps(promotion_gate(...), sort_keys=True) under today's `pair` rule on _thin_frame, recorded from
# main before the fallback existed: the candidate sharper for men, then the same model
PAIR_ON_MAIN = ["61101a1d1f8755160cb3b93e6aa741bc4f768486f773d0ab0ef78baf0e6ef870",
                "eadbbc09a647d6692844e621f0654f08320c1b51272ebb35d078e29b6788fc07"]


@pytest.mark.parametrize("settings", [{}, {"PROMOTION_BIAS_MIN_POSITIVES": "30"},
                                      {"PROMOTION_BIAS_RULE": "pair", "PROMOTION_BIAS_MIN_POSITIVES": "100000"}])
def test_the_default_pair_output_is_byte_identical_on_this_frame(monkeypatch, settings):
    import hashlib
    import json

    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    test, y, noise = _thin_frame()
    cand, cur = _sharper_for_men(test, y, noise)
    got = [hashlib.sha256(json.dumps(_gate(c, cur, test), sort_keys=True).encode()).hexdigest() for c in (cand, cur)]
    assert got == PAIR_ON_MAIN
