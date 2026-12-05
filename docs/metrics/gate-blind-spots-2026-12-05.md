# Promotion gate blind spots: the one-group fallback, a bias check that runs, and both rules again (2026-12-05)

> Demo on synthetic data. Not clinically validated.

Owner decision: keep `pair` as the live gate default; fix the gate's blind spots, then rerun both rules and report.
Nothing here promotes a model or changes the live model, its targets, thresholds, selection or the live gate
default. The background is [retrain-candidates-2026-12-05.md](retrain-candidates-2026-12-05.md) (PR #142), section 4
and "Not done".

## 1. The soft rule's fallback covers the one-group case

The blind spot (PR #142, section 4): under the soft rule (`PROMOTION_BIAS_RULE=max_gap_interval` with the 0.03 point
cap and the 30-positive minimum), a dimension with exactly one group at `PROMOTION_BIAS_MIN_POSITIVES` had no gap to
compare, so the soft rule judged nothing there. The PR #140 fallback covered only a dimension with no group at the
minimum, so this case was judged by neither rule, even when the pair rule could compare the groups. ER gender in
PR #142 had this shape: not M with 34 test positives, M with 24, both stable for the pair rule (20 positives and 20
negatives each).

Change (`app/ml/retrain.py`, `promotion_gate`): a dimension with fewer than two groups at the minimum, so none or
exactly one, falls back to the pair rule for that dimension. It is listed in `pair_fallback`; `not_judged` keeps the
note "only one group with at least 30 test positives, so this rule has no gap to compare" and adds either "so the
pair rule judged it" or, when the pair rule has no stable pair there either, "so neither rule judged it"; a pair-rule
block names `blocked_by: ["pair_fallback"]` and the reason says "as only one gender group has at least 30 test
positives". The settings are the existing ones (`PROMOTION_BIAS_RULE`, `PROMOTION_BIAS_POINT_CAP`,
`PROMOTION_BIAS_MIN_POSITIVES`); no new setting, and no minimum changed.

The live default, `pair`, does not reach this code: its output is byte-identical to main (012b27f).

Tests (`backend/tests/test_bias_rule_one_group.py`, on a 2,000-row frame with the ER gender shape, 24 and 34
positives):

- a candidate much sharper for men: on main the soft rule promoted it (gender: "only one group ... no gap to
  compare", nothing judged); now the pair fallback blocks it on gender (gap widened by 0.074), and the gender
  block is exactly what the pair rule itself reports;
- the same model, and a candidate whose gender gap widens by 0.01 or less, still pass;
- two groups at the minimum keep the soft rule; a lower minimum (20) judges gender with the soft rule again;
- the `pair` output on this frame has the sha256 recorded from main, unset, set to `pair`, set to a typo, and with
  the soft rule's settings changed.

Two existing tests asserted the old behaviour for this exact case and were updated to the owner's decision, in the
stricter direction only: `test_bias_rule_limits.py::TestMinimumPositives::test_a_group_under_the_minimum_is_left_out_and_listed`
(a candidate much sharper for a 26-positive group promoted unjudged; it now blocks through the fallback, and its
other checks are unchanged) and `test_bias_rule_not_judged.py::test_a_dimension_with_a_group_at_the_minimum_keeps_the_soft_rule`
(renamed `test_a_dimension_with_one_group_at_the_minimum_falls_back_too`; it asserted `pair_fallback == []`).

Still not covered, said plainly: in a dimension with two or more groups at the minimum, a group under it is judged by
neither rule (the soft rule leaves it out, and the pair fallback applies only to dimensions with fewer than two
groups at the minimum). That is how the minimum was designed in PR #140 and is not changed here.
