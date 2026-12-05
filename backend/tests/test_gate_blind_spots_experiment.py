"""scripts/retrain_candidates_experiment.py additions for the 2026-12-05 gate blind spots: judged_dimensions (which
bias dimensions each gate rule can judge on a test slice) must agree with what app.ml.retrain.promotion_gate actually
judges, and --out-file writes the run where it is told, so a rerun cannot overwrite PR #142's committed json."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import retrain_candidates_experiment as rc  # noqa: E402

from app.ml import retrain  # noqa: E402
from tests.test_bias_rule_one_group import _er_gender_frame  # noqa: E402
from tests.test_override_labels import _Fixed, _gate_frame, _score  # noqa: E402

T = "er_visit_30d"


@pytest.fixture(autouse=True)
def _no_shell_settings(monkeypatch):
    for name in ("PROMOTION_BIAS_RULE", "PROMOTION_BIAS_POINT_CAP", "PROMOTION_BIAS_MIN_POSITIVES"):
        monkeypatch.delenv(name, raising=False)


def _soft_entry(test, y, noise):
    p = _score(y, noise, 1.0)
    gate = retrain.promotion_gate({T: {"model": _Fixed(p)}}, {T: {"model": _Fixed(p)}}, test, set(),
                                  rule="max_gap_interval", rounds=10)
    return gate["targets"][T]


def _judged_by_the_gate(entry) -> dict:
    """The dimensions the soft gate judged, read from its own output."""
    fallback_judged = [d for d in entry["pair_fallback"]
                       if any(n.startswith(f"{d}:") and n.endswith("so the pair rule judged it")
                              for n in entry["not_judged"])]
    return {"soft": sorted(d for d, w in entry["max_gap_by_dimension"].items() if w["widened_by_95"] is not None),
            "pair_fallback": sorted(fallback_judged)}


def test_the_er_gender_shape_is_judged_by_the_pair_fallback_only():
    test, y, _ = _er_gender_frame()
    j = rc.judged_dimensions(test, T)
    assert j == {"pair": ["gender"], "soft": [], "pair_fallback": ["gender"], "neither": ["age_band"]}


def test_large_groups_are_judged_by_the_soft_rule():
    test, _, _ = _gate_frame()
    j = rc.judged_dimensions(test, T)
    assert j["soft"] == ["age_band", "gender"] and j["pair_fallback"] == [] and j["neither"] == []


def test_one_group_at_the_minimum_without_a_stable_partner_is_judged_by_neither():
    """Men: 40 positives; others: 15 positives (under 20, so no stable pair for the fallback)."""
    rng = np.random.default_rng(5)
    n = 1500
    gender = np.zeros(n, int)
    gender[:700] = 1
    y = np.zeros(n, int)
    y[:40] = 1
    y[700:715] = 1
    test = pd.DataFrame({"row": np.arange(n), "gender_m": gender, "age": rng.integers(18, 90, n), T: y})
    assert "gender" in rc.judged_dimensions(test, T)["neither"]
    entry = _soft_entry(test, y, rng.normal(0, 1, n))
    assert any(x.startswith("gender: only one group") and x.endswith("so neither rule judged it")
               for x in entry["not_judged"])


@pytest.mark.parametrize("seed,rate,n", [(1, 0.02, 2000), (2, 0.03, 3000), (3, 0.05, 2000), (4, 0.3, 1500),
                                         (5, 0.012, 6000), (6, 0.04, 1000)])
def test_judged_dimensions_agrees_with_the_gate(seed, rate, n):
    rng = np.random.default_rng(seed)
    test = pd.DataFrame({"row": np.arange(n), "gender_m": rng.integers(0, 2, n), "age": rng.integers(18, 90, n),
                         T: (rng.random(n) < rate).astype(int)})
    y = test[T].to_numpy()
    j = rc.judged_dimensions(test, T)
    assert _judged_by_the_gate(_soft_entry(test, y, rng.normal(0, 1, n))) == {"soft": j["soft"],
                                                                             "pair_fallback": j["pair_fallback"]}
    assert sorted(j["soft"] + j["pair_fallback"] + j["neither"]) == ["age_band", "gender"]


def test_out_file_writes_to_the_given_path(tmp_path, monkeypatch):
    monkeypatch.setattr(rc, "run_gate", lambda args: {"mode": "gate"})
    target = tmp_path / "gate-30k.json"
    rc.main(["gate", "--out-file", str(target)])
    assert json.loads(target.read_text())["mode"] == "gate"


def test_a_group_with_too_few_negatives_is_not_counted_as_judged():
    rng = np.random.default_rng(21)
    n, men = 1045, 45
    gender = np.zeros(n, int)
    gender[:men] = 1
    y = np.zeros(n, int)
    y[:40] = 1
    y[men:men + 60] = 1
    test = pd.DataFrame({"row": np.arange(n), "gender_m": gender, "age": rng.integers(18, 90, n), T: y})
    j = rc.judged_dimensions(test, T)
    assert "gender" in j["neither"]
    assert _judged_by_the_gate(_soft_entry(test, y, rng.normal(0, 1, n)))["soft"] == j["soft"]
