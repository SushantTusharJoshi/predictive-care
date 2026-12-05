"""docs/metrics/gate-blind-spots-2026-12-05.md says what the saved gate runs say, so the page cannot drift from the
numbers behind it. 10k: PR #142's data under the gate with the one-group fallback
(gate-blind-spots-10k-2026-12-05.json); 30k: a 30,000-patient cohort from the same generator
(gate-blind-spots-30k-2026-12-05.json)."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
METRICS = ROOT / "docs" / "metrics"
DOC = (METRICS / "gate-blind-spots-2026-12-05.md").read_text()
G10 = json.loads((METRICS / "gate-blind-spots-10k-2026-12-05.json").read_text())
G30 = json.loads((METRICS / "gate-blind-spots-30k-2026-12-05.json").read_text())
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


def _judged(g):
    return sum(len(j["soft"]) + len(j["pair_fallback"]) for j in g["judged_dimensions"].values())


def test_the_30k_cohort_keeps_the_split_and_judges_25_of_28():
    assert G30["data"]["n_patients"] == 30000 and G30["data"]["index_date"] == "2026-05-23"
    assert G30["split"] == {"train": 21000, "calibration": 3000, "test": 6000}
    assert (_judged(G10), _judged(G30)) == (10, 25)
    assert G30["judged_dimensions"]["er_visit_7d"]["pair_fallback"] == ["gender"]
    assert "it judges 25 of 28" in DOC
    for target, j in G30["judged_dimensions"].items():
        row = next(line for line in DOC.splitlines() if line.startswith(f"| {target} |"))
        assert row.rstrip(" |").split("| ")[-1].startswith(f"{len(j['soft']) + len(j['pair_fallback'])} of 4"), row


def test_who_each_rule_promotes_on_the_30k_cohort():
    names = list(G30["candidates"])
    assert len(names) == 13
    assert promoted(G30, LIVE, PAIR) == [] and promoted(G30, SHORT, PAIR) == []
    assert promoted(G30, LIVE, SOFT) == [n for n in names if n != "live: stacked"]
    assert promoted(G30, SHORT, SOFT) == []
    assert not any("wholly above" in b for c in G30["candidates"].values() for g in c["gate"].values()
                   for b in g[SOFT]["bias_blocks"])
    assert "12 of 13, every candidate except `live: stacked`" in DOC


def test_without_the_one_group_fallback_two_short_horizon_candidates_would_have_passed_unjudged():
    would = [n for n, c in G30["candidates"].items()
             if not c["gate"][SHORT][SOFT]["auc_blocks"]
             and all("as only one" in b for b in c["gate"][SHORT][SOFT]["bias_blocks"])]
    assert would == ["prior: logreg", "prior: stacked"]
    assert "`prior: logreg` and `prior: stacked`, would have been promoted" in DOC


def test_all_logreg_er_is_judged_on_every_dimension_at_30k_and_passes():
    er = G30["candidates"]["all: logreg"]["gate"][LIVE][SOFT]["per_target"]["er_visit_30d"]
    assert sorted(er["max_gap_by_dimension"]) == ["adherence_archetype", "age_band", "gender", "insurance_type"]
    assert er["pair_fallback"] == [] and er["not_judged"] == []
    for dim, w in er["max_gap_by_dimension"].items():
        assert w["widened_by"] < 0 and w["widened_by_95"][0] < 0, dim
        assert f"{w['current_gap']:.4f} to {w['candidate_gap']:.4f}" in DOC, dim
