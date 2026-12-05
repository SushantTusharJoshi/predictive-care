"""docs/metrics/gate-blind-spots-2026-12-05.md says what the saved gate runs say, so the page cannot drift from the
numbers behind it. 10k: PR #142's data under the gate with the one-group fallback
(gate-blind-spots-10k-2026-12-05.json)."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
METRICS = ROOT / "docs" / "metrics"
DOC = (METRICS / "gate-blind-spots-2026-12-05.md").read_text()
G10 = json.loads((METRICS / "gate-blind-spots-10k-2026-12-05.json").read_text())
G142 = json.loads((METRICS / "retrain-gate-2026-12-05.json").read_text())
PAIR, SOFT = "pair (live default)", "soft + cap + minimum + fallback"
LIVE, SHORT = "live targets", "7 and 14-day targets"


def promoted(g, group, rule):
    return [k for k, v in g["candidates"].items() if v["gate"][group][rule]["promote"]]


def test_the_10k_run_is_pr_142s_data_and_its_decisions_did_not_change():
    assert G10["data"]["index_date"] == G142["data"]["index_date"] == "2026-05-23"
    assert G10["split"] == G142["split"] == {"train": 7000, "calibration": 1000, "test": 2000}
    assert list(G10["candidates"]) == list(G142["candidates"])
    for name, c in G10["candidates"].items():
        for group, rules in c["gate"].items():
            for rule, d in rules.items():
                old = G142["candidates"][name]["gate"][group][rule]
                assert (d["promote"], d["auc_blocks"], d["bias_blocks"]) == \
                    (old["promote"], old["auc_blocks"], old["bias_blocks"]), (name, group, rule)
    assert "the extended fallback changed no decision" in DOC


def test_who_each_rule_promotes_on_the_10k_data():
    assert promoted(G10, LIVE, PAIR) == []
    assert promoted(G10, LIVE, SOFT) == ["all: logreg"]
    four = ["all: logreg", "all: stacked", "all: selected", "prior: logreg"]
    assert promoted(G10, SHORT, PAIR) == promoted(G10, SHORT, SOFT) == four
    assert "`pair` (live default), live targets: none of the 13" in DOC


def test_all_logreg_er_is_judged_on_gender_by_the_fallback_and_passes():
    er = G10["candidates"]["all: logreg"]["gate"][LIVE][SOFT]["per_target"]["er_visit_30d"]
    assert er["pair_fallback"] == ["adherence_archetype", "age_band", "gender", "insurance_type"]
    assert "gender: only one group with at least 30 test positives, so the pair rule judged it" in er["not_judged"]
    assert er["max_gap_widening"] < 0                     # the only stable pair, gender, narrows
    assert f"a widening of {er['max_gap_widening']:.4f}" in DOC
    assert G10["judged_dimensions"]["er_visit_30d"] == {"pair": ["gender"], "soft": [], "pair_fallback": ["gender"],
                                                        "neither": ["adherence_archetype", "age_band",
                                                                    "insurance_type"]}


def test_the_er_gender_aucs_in_the_doc_come_from_the_10k_run():
    gender = "gender: not M (female or not recorded)"
    cur = G10["current_model"]["er_visit_30d"]["stored"]["group_roc_auc"]
    cand = G10["candidates"]["all: logreg"]["stored"]["er_visit_30d"]["group_roc_auc"]
    for g in (cur, cand):
        assert f"M {g['gender: M']:.4f}, not M {g[gender]:.4f}" in DOC
        assert f"{g[gender] - g['gender: M']:.4f}" in DOC


def test_the_judged_counts_in_the_doc_match_the_10k_run():
    for target, j in G10["judged_dimensions"].items():
        n = len(j["soft"]) + len(j["pair_fallback"])
        row = next(line for line in DOC.splitlines() if line.startswith(f"| {target} |"))
        assert f"| {n} of 4" in row, (target, row)


def test_intervals_are_recorded_for_every_candidate_and_target():
    for c in G10["candidates"].values():
        for t, s in c["stored"].items():
            lo, hi = s["test_roc_auc_95"]
            assert lo <= s["test_roc_auc"] <= hi, t
            assert c["minus_current_roc_auc_95"][t] is not None


def test_the_live_gate_default_is_still_pair():
    from app.ml import retrain
    assert retrain.bias_rule({}) == "pair"
