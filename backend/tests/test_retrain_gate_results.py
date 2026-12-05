"""The gate decisions stated in docs/metrics/retrain-candidates-2026-12-05.md match the saved run
(docs/metrics/retrain-gate-2026-12-05.json), so the page cannot drift from the numbers behind it."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GATE = json.loads((ROOT / "docs" / "metrics" / "retrain-gate-2026-12-05.json").read_text())
DOC = (ROOT / "docs" / "metrics" / "retrain-candidates-2026-12-05.md").read_text()
PAIR, SOFT = "pair (live default)", "soft + cap + minimum + fallback"


def promoted(group: str, rule: str) -> list[str]:
    return [k for k, v in GATE["candidates"].items() if v["gate"][group][rule]["promote"]]


def test_the_live_rule_promotes_nothing_on_the_live_targets():
    assert len(GATE["candidates"]) == 13
    assert promoted("live targets", PAIR) == []
    assert "`pair` (live default), live targets: none of the 13" in DOC


def test_the_soft_rule_promotes_only_all_logreg_on_the_live_targets():
    assert promoted("live targets", SOFT) == ["all: logreg"]
    blocked = {k: v["gate"]["live targets"][SOFT] for k, v in GATE["candidates"].items() if k != "all: logreg"}
    assert all(any("point cap" in r for r in g["bias_blocks"]) or g["auc_blocks"] for g in blocked.values())
    assert not any("wholly above" in r for g in blocked.values() for r in g["bias_blocks"])   # every block is the cap


def test_er_has_no_judged_bias_dimension_under_the_soft_rule():
    er = GATE["candidates"]["all: logreg"]["gate"]["live targets"][SOFT]["per_target"]["er_visit_30d"]
    assert er["max_gap_by_dimension"] == {}
    assert len(er["not_judged"]) == 4


def test_both_rules_promote_the_same_four_on_the_7_and_14_day_targets():
    four = ["all: logreg", "all: stacked", "all: selected", "prior: logreg"]
    assert promoted("7 and 14-day targets", PAIR) == promoted("7 and 14-day targets", SOFT) == four
    for k in four:
        for t, e in GATE["candidates"][k]["gate"]["7 and 14-day targets"][SOFT]["per_target"].items():
            assert e["max_gap_by_dimension"] == {}, (k, t)    # no bias dimension judged at these sizes


def test_the_live_gate_default_is_still_pair():
    from app.ml import retrain
    assert retrain.bias_rule({}) == "pair"
