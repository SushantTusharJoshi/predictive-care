"""Under the soft bias rule, a dimension that falls back to the pair rule is named once in `not_judged`, with what
actually happened (the pair rule judged it, or neither rule did). Until 2026-12-06 a dimension with exactly one group
at the minimum was listed twice: once as "so this rule has no gap to compare" and again as "so the pair rule judged
it" (staging retrain 2026-12-05, er_visit_30d: adherence_archetype, age_band and insurance_type each twice). Only that
wording changed: the promote decision, the reasons and every other field of the gate output are the same as before,
checked against hashes recorded from main (c72eb88) before the change."""
import hashlib
import json

import numpy as np
import pandas as pd
import pytest

from app.ml import retrain
from tests.test_bias_rule_limits import _small_group_frame
from tests.test_bias_rule_one_group import _er_gender_frame, _sharper_for_men
from tests.test_override_labels import _Fixed, _gate_frame

SOFT = "max_gap_interval"
T = "er_visit_30d"


@pytest.fixture(autouse=True)
def _no_shell_settings(monkeypatch):
    for name in ("PROMOTION_BIAS_RULE", "PROMOTION_BIAS_POINT_CAP", "PROMOTION_BIAS_MIN_POSITIVES"):
        monkeypatch.delenv(name, raising=False)


def _gate(cand, cur, test, **kw):
    return retrain.promotion_gate({T: {"model": _Fixed(cand)}}, {T: {"model": _Fixed(cur)}}, test, set(), **kw)


def _staging_shape():
    """2,000 rows, 90 positives, the staging 2026-12-05 ER shape: archetype, age band and insurance type each have
    exactly one group at 30 test positives (40) and two more with 25 each, stable for the pair rule (20 positives and
    20 negatives); gender has two groups at the minimum (45 and 45), so the soft rule judges it."""
    rng = np.random.default_rng(1205)
    n = 2000
    y = np.zeros(n, int)
    y[:90] = 1
    arche = np.array(["good"] * n, dtype=object)
    arche[:40], arche[40:65], arche[65:90] = "poor", "moderate", "good"
    arche[90:700], arche[700:1400] = "poor", "moderate"
    age = rng.integers(18, 45, n)
    age[:40], age[40:65], age[65:90] = 70, 50, 85
    age[90:700], age[700:1300], age[1300:1700] = 70, 50, 85
    ins = np.array(["employer"] * n, dtype=object)
    ins[:40], ins[40:65], ins[65:90] = "medicare", "medicaid", "private"
    ins[90:700], ins[700:1200], ins[1200:1600] = "medicare", "medicaid", "private"
    gender = np.zeros(n, int)
    gender[:45] = 1
    gender[90:1045] = 1
    test = pd.DataFrame({"row": np.arange(n), "gender_m": gender, "age": age, "adherence_archetype": arche, T: y})
    for c in ("medicaid", "medicare", "private", "uninsured"):
        test[f"insurance_{c}"] = (ins == c).astype(int)
    return test, y, rng.normal(0, 1, n)


def _neither_frame():
    """Men: 40 positives; others: 15 (under 20, so the pair rule has no stable pair either)."""
    rng = np.random.default_rng(5)
    n = 1500
    gender = np.zeros(n, int)
    gender[:700] = 1
    y = np.zeros(n, int)
    y[:40] = 1
    y[700:715] = 1
    test = pd.DataFrame({"row": np.arange(n), "gender_m": gender, "age": rng.integers(18, 90, n), T: y})
    return test, y, rng.normal(0, 1, n)


def _cases():
    """(name, candidate scores, current scores, test frame): the gate fixtures the soft rule's fallback tests use."""
    out = []
    for name, frame in (("er_gender", _er_gender_frame), ("small_group", _small_group_frame),
                        ("staging_shape", _staging_shape), ("neither", _neither_frame), ("large", _gate_frame)):
        test, y, noise = frame()
        cand, cur = _sharper_for_men(test, y, noise)
        out += [(f"{name}: sharper for men", cand, cur, test), (f"{name}: same model", cur, cur, test)]
    return out


CASES = _cases()


def _dimension_lines(entry, dim):
    """not_judged lines about the whole dimension (per-group notes like "M has at least 30 ... " are not counted)."""
    return [x for x in entry["not_judged"] if x.startswith(f"{dim}: no group") or x.startswith(f"{dim}: only one group")]


def test_the_staging_shape_has_one_group_at_the_minimum_in_three_dimensions():
    test, y, noise = _staging_shape()
    entry = _gate(noise, noise, test, rule=SOFT, rounds=20)["targets"][T]
    assert entry["pair_fallback"] == ["adherence_archetype", "age_band", "insurance_type"]
    assert "gender" in entry["max_gap_by_dimension"]


@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
def test_every_fallback_dimension_is_named_once(case):
    _, cand, cur, test = case
    entry = _gate(cand, cur, test, rule=SOFT, rounds=20)["targets"][T]
    for dim in entry["pair_fallback"]:
        lines = _dimension_lines(entry, dim)
        assert len(lines) == 1, (dim, lines)
        assert lines[0].endswith("so the pair rule judged it") or lines[0].endswith("so neither rule judged it")
    assert not any("has no gap to compare" in x for x in entry["not_judged"])
    assert len(entry["not_judged"]) == len(set(entry["not_judged"]))


def test_the_staging_shape_reads_one_line_per_dimension():
    test, y, noise = _staging_shape()
    entry = _gate(noise, noise, test, rule=SOFT, rounds=20)["targets"][T]
    assert entry["not_judged"] == [
        f"{dim}: only one group with at least 30 test positives, so the pair rule judged it"
        for dim in ("adherence_archetype", "age_band", "insurance_type")]


def _without_not_judged(gate):
    gate = json.loads(json.dumps(gate))
    for entry in gate["targets"].values():
        entry.pop("not_judged", None)
    return hashlib.sha256(json.dumps(gate, sort_keys=True).encode()).hexdigest()


# sha256 of json.dumps(promotion_gate(..., rule="max_gap_interval", rounds=20), sort_keys=True) with `not_judged`
# taken out, recorded from main (c72eb88) before this change
SOFT_ON_MAIN = {
    "er_gender: sharper for men": "602cc03b266cfab3b9501d223aab566674eed19199179c0a63116a24a864c5a5",
    "er_gender: same model": "bdf6de735b603925a9a8c023c7f0fe80b2498b84526501572f9f46746955a5d5",
    "small_group: sharper for men": "cb797c3d7135c017e838d538ae2d999a3e1a10926292f399adcc223d90092fb4",
    "small_group: same model": "a1722079af48264eee2233c424ab58271e64c5011619f88b4af8fa7062dd505f",
    "staging_shape: sharper for men": "94b1aa3fe12ce2548c88de11318f55733cf897ed34d65df0bbc83af12c1196ee",
    "staging_shape: same model": "4ab4ac70c081ff69058064c08aa7aa4ef41a72cda50dcdede2d924abc23d44eb",
    "neither: sharper for men": "694ae38edb8792c25ce6ceae5414c19f9b98e067abef5f7d4933f8eb3d5b26b4",
    "neither: same model": "a7e429a00a8a99f29652f06f9f569a092d18a2c9ca62a27c6418c0e9daecd454",
    "large: sharper for men": "7567c2316fbe2bfa6f73c27125d8facbe88b105340c03e6909e33fb3a4a8eb39",
    "large: same model": "b7800c1e1d8d339bfc6e69c7d917e80d5b0ec5e73415f6d39aac9195afffca8e",
}
# sha256 of json.dumps(not_judged) on main (c72eb88) with its "so this rule has no gap to compare" lines left out:
# every other line is kept, word for word and in order
NOT_JUDGED_ON_MAIN_WITHOUT_THE_DUPLICATE = {
    "er_gender: sharper for men": "358a37de6a29efe20085c1cbfbd3eff80379d82abbfc4bbcdc5581cd202a8feb",
    "er_gender: same model": "358a37de6a29efe20085c1cbfbd3eff80379d82abbfc4bbcdc5581cd202a8feb",
    "small_group: sharper for men": "9fce94d64c593c10375dc420e6c9ec47ee6b6b661a519c3413e2ee1816ca6f2c",
    "small_group: same model": "9fce94d64c593c10375dc420e6c9ec47ee6b6b661a519c3413e2ee1816ca6f2c",
    "staging_shape: sharper for men": "b7c56cae9e7674e33ff965593a107e842317abf90356645d7ac232ecfcb3b560",
    "staging_shape: same model": "b7c56cae9e7674e33ff965593a107e842317abf90356645d7ac232ecfcb3b560",
    "neither: sharper for men": "953e81d1119fa1d024bab1159f1419ae0b53cdf01e5d46e4184a06e01934e17f",
    "neither: same model": "953e81d1119fa1d024bab1159f1419ae0b53cdf01e5d46e4184a06e01934e17f",
    "large: sharper for men": "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945",
    "large: same model": "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945",
}


# The same decisions in words, recorded from main (c72eb88): promote, pair_fallback, the dimensions that block, and the
# number of reasons. A failure here reads directly; the hashes below also cover every number in the output.
DECISIONS_ON_MAIN = {
    "er_gender: sharper for men": (False, ["age_band", "gender"], ["gender"], 1),
    "er_gender: same model": (True, ["age_band", "gender"], [], 0),
    "small_group: sharper for men": (False, ["gender"], ["gender"], 1),
    "small_group: same model": (True, ["gender"], [], 0),
    "staging_shape: sharper for men": (False, ["adherence_archetype", "age_band", "insurance_type"],
                                       ["adherence_archetype", "age_band", "gender", "insurance_type"], 10),
    "staging_shape: same model": (True, ["adherence_archetype", "age_band", "insurance_type"], [], 0),
    "neither: sharper for men": (True, ["age_band", "gender"], [], 0),
    "neither: same model": (True, ["age_band", "gender"], [], 0),
    "large: sharper for men": (False, [], ["gender"], 1),
    "large: same model": (True, [], [], 0),
}


@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
def test_the_decisions_read_the_same_as_on_main(case):
    name, cand, cur, test = case
    gate = _gate(cand, cur, test, rule=SOFT, rounds=20)
    entry = gate["targets"][T]
    got = (gate["promote"], entry["pair_fallback"], sorted({b["dimension"] for b in entry["bias_widened"]}),
           len(gate["reasons"]))
    assert got == DECISIONS_ON_MAIN[name]


@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
def test_decisions_reasons_and_every_other_field_are_unchanged(case):
    name, cand, cur, test = case
    gate = _gate(cand, cur, test, rule=SOFT, rounds=20)
    assert _without_not_judged(gate) == SOFT_ON_MAIN[name]
    kept = json.dumps(gate["targets"][T].get("not_judged", []))
    assert hashlib.sha256(kept.encode()).hexdigest() == NOT_JUDGED_ON_MAIN_WITHOUT_THE_DUPLICATE[name]


def test_the_cases_cover_both_decisions_and_both_fallback_outcomes():
    gates = {c[0]: _gate(c[1], c[2], c[3], rule=SOFT, rounds=20) for c in CASES}
    assert {g["promote"] for g in gates.values()} == {True, False}
    notes = [x for g in gates.values() for x in g["targets"][T].get("not_judged", [])]
    assert any(x.endswith("so the pair rule judged it") for x in notes)
    assert any(x.endswith("so neither rule judged it") for x in notes)
