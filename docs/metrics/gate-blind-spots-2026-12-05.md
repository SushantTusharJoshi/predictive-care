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
positives". A group counts toward the two only if the soft rule can compare it, that is with 20 test negatives
as well (independent review: a group with 30 positives but fewer than 20 negatives used to count, so its dimension
could be skipped silently); such a group is named in `not_judged`. The settings are the existing ones (`PROMOTION_BIAS_RULE`, `PROMOTION_BIAS_POINT_CAP`,
`PROMOTION_BIAS_MIN_POSITIVES`); no new setting, and no minimum changed.

The live default, `pair`, does not reach this code: its output is byte-identical to main (012b27f).

Tests (`backend/tests/test_bias_rule_one_group.py`, on a 2,000-row frame with the ER gender shape, 24 and 34
positives):

- a candidate much sharper for men: on main the soft rule promoted it (gender: "only one group ... no gap to
  compare", nothing judged); now the pair fallback blocks it on gender (gap widened by 0.074), and the gender
  block is exactly what the pair rule itself reports;
- the same model, and a candidate whose gender gap widens by 0.01 or less, still pass;
- two groups at the minimum keep the soft rule; a lower minimum (20) judges gender with the soft rule again;
- a dimension whose second group at 30 positives has only 5 negatives falls back too;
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

## 2. Letting the bias check run on ER and the 7 and 14-day targets

The two options in the brief were (a) a larger evaluation cohort from the same seeded generator, with the generator
code, planted rule, labels and the 70/10/20 time split unchanged, or (b) judging on pooled dimensions.

Chosen: (a), a larger cohort. Why it is the safer of the two:

- It changes nothing about what the gate checks: the same four dimensions (adherence archetype, age band, gender,
  insurance type), the same groups, the same minimums (20 positives and 20 negatives for the pair rule, 30
  positives for the soft rule). It only gives the gate more test patients to judge.
- Pooling changes the check itself. Merged groups can average away a gap between the groups that were merged, and
  the cut points (which age bands or insurance types to merge) are a choice that could be made after seeing which
  one passes.
- Pooling cannot reach the smallest targets at today's size anyway: er_visit_7d has 19 test positives in all and
  er_visit_14d 36, so no pooled group can reach 30 positives, and er_visit_7d cannot even give two groups of 20.

How (local only, own Postgres 16): `app.data.ingest_synthea.generate_fallback(30000)` unchanged, with the
generator's clock pinned to 2026-08-21 the same way as PR #118's 10,000-patient cohort (only `date.today()` is
pinned), then `rearrange_outcomes` unchanged (seed 20261127), then the live 70/10/20 time split. The generator
hard-codes its own seed (`random.seed(42)`), so "another seed" would need a generator change; more patients is the
only way that leaves its code alone. Because of that fixed seed, the first 10,000 patients get the same demographic
draws as PR #118's cohort; their doses, visits, labs and outcomes are new draws. 30,000 is the largest cohort that
finishes inside today's window on this machine (the generator writes about 22 million dose rows per 10,000
patients, about 36 minutes).

What "judged" means here (`judged_dimensions` in `backend/scripts/retrain_candidates_experiment.py`; it reads group
sizes only, and `backend/tests/test_gate_blind_spots_experiment.py` checks it against what `promotion_gate`
actually judges): the pair rule judges a dimension with two or more groups of 20 positives and 20 negatives; the
soft rule judges a dimension with two or more such groups at 30 positives, and sends a dimension with fewer than
two groups at 30 to the pair rule (section 1), which judges it when it has a pair to compare.

Dimensions judged per target, out of four (the PR #142 data is the same 10,000-patient copy, checked: index date
2026-05-23 and the same test positives on every target):

| Target | Test positives 10k / 30k | Pair rule judges, 10k / 30k | Soft rule as PR #142 left it, 10k | Soft rule with the one-group fallback, 10k | Same, 30k |
|---|---|---|---|---|---|
| er_visit_30d | 58 / 193 | 1 / 4 of 4 | 0 of 4 | 1 of 4 (pair fallback: gender) | 4 of 4 (soft: adherence_archetype, age_band, gender, insurance_type) |
| care_need_90d | 352 / 1060 | 4 / 4 of 4 | 4 of 4 (soft: adherence_archetype, age_band, gender, insurance_type) | 4 of 4 (soft: adherence_archetype, age_band, gender, insurance_type) | 4 of 4 (soft: adherence_archetype, age_band, gender, insurance_type) |
| care_need_30d | 124 / 408 | 4 / 4 of 4 | 4 of 4 (soft: adherence_archetype, age_band, gender, insurance_type) | 4 of 4 (soft: adherence_archetype, age_band, gender, insurance_type) | 4 of 4 (soft: adherence_archetype, age_band, gender, insurance_type) |
| care_need_7d | 30 / 101 | 0 / 4 of 4 | 0 of 4 | 0 of 4 | 4 of 4 (soft: gender; pair fallback: adherence_archetype, age_band, insurance_type) |
| care_need_14d | 68 / 204 | 1 / 4 of 4 | 0 of 4 | 1 of 4 (pair fallback: gender) | 4 of 4 (soft: adherence_archetype, age_band, gender, insurance_type) |
| er_visit_7d | 19 / 49 | 0 / 1 of 4 | 0 of 4 | 0 of 4 | 1 of 4 (pair fallback: gender) |
| er_visit_14d | 36 / 95 | 0 / 4 of 4 | 0 of 4 | 0 of 4 | 4 of 4 (soft: adherence_archetype, gender; pair fallback: age_band, insurance_type) |

Before and after, in short: on the PR #142 data the soft rule as PR #142 left it judged 8 dimension-target pairs out
of 28 (care_need_30d and care_need_90d only); the one-group fallback adds ER gender and care_need_14d gender (10).
On 30,000 patients it judges 25 of 28: every dimension of every target except er_visit_7d, where only gender can be
judged (49 test positives: no group reaches 30, and only gender has two groups with 20 positives each). A cohort of
about 40,000 to 50,000 patients would be needed before er_visit_7d's other dimensions can be judged (not verified).

## 3. Both rules on every PR #142 candidate

Command: `backend/scripts/retrain_candidates_experiment.py gate --out-file ...`, with the rules passed explicitly
(`pair`, and `max_gap_interval` with the 0.03 point cap, the 30-positive minimum and the fallback, now including the
one-group case). Same candidates and recipe as PR #142: the four live candidates and the stacked meta-learner on
the `live`, `prior` and `all` input sets, selection on the calibration (validation) slice only, every candidate
calibrated as it would be served, the test slice read once for the report and by the gate for each decision, 95%
patient bootstrap intervals (200 rounds), and the current model is what live training gives on the same data.

### 3a. On the PR #142 data (10,000 patients; numbers in [gate-blind-spots-10k-2026-12-05.json](gate-blind-spots-10k-2026-12-05.json))

Every test ROC-AUC and every decision is identical to PR #142's run: the extended fallback changed no decision.
It now judges two dimensions it skipped before, ER gender and care_need_14d gender, and no candidate widens either
gap by more than 0.01.

Live targets (PR #142 data):

| Candidate | Test ROC-AUC candidate (current), er_visit_30d / care_need_90d / care_need_30d | Pair (live default) | Soft + cap + minimum + one-group fallback |
|---|---|---|---|
| all: logreg | 0.8698 (0.8559) / 0.7723 (0.7450) / 0.7466 (0.7163) | blocks: bias blocks (18) | promotes |
| all: xgboost | 0.8538 (0.8559) / 0.7582 (0.7450) / 0.7416 (0.7163) | blocks: AUC blocks: er_visit_30d; bias blocks (17) | blocks: AUC blocks: er_visit_30d; bias blocks (1) |
| all: lightgbm | 0.8502 (0.8559) / 0.7569 (0.7450) / 0.7209 (0.7163) | blocks: AUC blocks: er_visit_30d; bias blocks (18) | blocks: AUC blocks: er_visit_30d; bias blocks (2) |
| all: ensemble | 0.8540 (0.8559) / 0.7588 (0.7450) / 0.7341 (0.7163) | blocks: AUC blocks: er_visit_30d; bias blocks (17) | blocks: AUC blocks: er_visit_30d; bias blocks (2) |
| all: stacked | 0.8652 (0.8559) / 0.7699 (0.7450) / 0.7508 (0.7163) | blocks: bias blocks (16) | blocks: bias blocks (1) |
| all: selected | 0.8698 (0.8559) / 0.7588 (0.7450) / 0.7508 (0.7163) | blocks: bias blocks (15) | blocks: bias blocks (1) |
| prior: logreg | 0.8726 (0.8559) / 0.7724 (0.7450) / 0.7491 (0.7163) | blocks: bias blocks (19) | blocks: bias blocks (1) |
| prior: xgboost | 0.8571 (0.8559) / 0.7589 (0.7450) / 0.7325 (0.7163) | blocks: bias blocks (16) | blocks: bias blocks (1) |
| prior: lightgbm | 0.8607 (0.8559) / 0.7582 (0.7450) / 0.7316 (0.7163) | blocks: bias blocks (14) | blocks: bias blocks (1) |
| prior: ensemble | 0.8607 (0.8559) / 0.7596 (0.7450) / 0.7341 (0.7163) | blocks: bias blocks (15) | blocks: bias blocks (1) |
| prior: stacked | 0.8769 (0.8559) / 0.7671 (0.7450) / 0.7524 (0.7163) | blocks: bias blocks (14) | blocks: bias blocks (1) |
| prior: selected | 0.8769 (0.8559) / 0.7671 (0.7450) / 0.7524 (0.7163) | blocks: bias blocks (14) | blocks: bias blocks (1) |
| live: stacked | 0.8525 (0.8559) / 0.7585 (0.7450) / 0.7198 (0.7163) | blocks: AUC blocks: er_visit_30d; bias blocks (9) | blocks: AUC blocks: er_visit_30d |

7 and 14-day targets (PR #142 data):

| Candidate | Test ROC-AUC candidate (current), care_need_7d / care_need_14d / er_visit_7d / er_visit_14d | Pair (live default) | Soft + cap + minimum + one-group fallback |
|---|---|---|---|
| all: logreg | 0.7621 (0.7473) / 0.7285 (0.7061) / 0.8714 (0.8600) / 0.8383 (0.8165) | promotes | promotes |
| all: xgboost | 0.6873 (0.7473) / 0.6965 (0.7061) / 0.8218 (0.8600) / 0.7913 (0.8165) | blocks: AUC blocks: care_need_14d, care_need_7d, er_visit_14d, er_visit_7d | blocks: AUC blocks: care_need_14d, care_need_7d, er_visit_14d, er_visit_7d |
| all: lightgbm | 0.7068 (0.7473) / 0.6971 (0.7061) / 0.8189 (0.8600) / 0.7852 (0.8165) | blocks: AUC blocks: care_need_14d, care_need_7d, er_visit_14d, er_visit_7d | blocks: AUC blocks: care_need_14d, care_need_7d, er_visit_14d, er_visit_7d |
| all: ensemble | 0.7035 (0.7473) / 0.7002 (0.7061) / 0.8267 (0.8600) / 0.7913 (0.8165) | blocks: AUC blocks: care_need_14d, care_need_7d, er_visit_14d, er_visit_7d | blocks: AUC blocks: care_need_14d, care_need_7d, er_visit_14d, er_visit_7d |
| all: stacked | 0.7690 (0.7473) / 0.7286 (0.7061) / 0.8758 (0.8600) / 0.8324 (0.8165) | promotes | promotes |
| all: selected | 0.7621 (0.7473) / 0.7285 (0.7061) / 0.8714 (0.8600) / 0.8324 (0.8165) | promotes | promotes |
| prior: logreg | 0.7495 (0.7473) / 0.7346 (0.7061) / 0.8695 (0.8600) / 0.8472 (0.8165) | promotes | promotes |
| prior: xgboost | 0.6907 (0.7473) / 0.6977 (0.7061) / 0.8396 (0.8600) / 0.8042 (0.8165) | blocks: AUC blocks: care_need_14d, care_need_7d, er_visit_14d, er_visit_7d | blocks: AUC blocks: care_need_14d, care_need_7d, er_visit_14d, er_visit_7d |
| prior: lightgbm | 0.7139 (0.7473) / 0.7012 (0.7061) / 0.8074 (0.8600) / 0.7758 (0.8165) | blocks: AUC blocks: care_need_14d, care_need_7d, er_visit_14d, er_visit_7d | blocks: AUC blocks: care_need_14d, care_need_7d, er_visit_14d, er_visit_7d |
| prior: ensemble | 0.7260 (0.7473) / 0.7018 (0.7061) / 0.8281 (0.8600) / 0.8009 (0.8165) | blocks: AUC blocks: care_need_14d, care_need_7d, er_visit_14d, er_visit_7d | blocks: AUC blocks: care_need_14d, care_need_7d, er_visit_14d, er_visit_7d |
| prior: stacked | 0.7466 (0.7473) / 0.7357 (0.7061) / 0.8720 (0.8600) / 0.8427 (0.8165) | blocks: AUC blocks: care_need_7d | blocks: AUC blocks: care_need_7d |
| prior: selected | 0.7466 (0.7473) / 0.7357 (0.7061) / 0.8720 (0.8600) / 0.8472 (0.8165) | blocks: AUC blocks: care_need_7d | blocks: AUC blocks: care_need_7d |
| live: stacked | 0.7510 (0.7473) / 0.7239 (0.7061) / 0.8591 (0.8600) / 0.7960 (0.8165) | blocks: AUC blocks: er_visit_14d, er_visit_7d | blocks: AUC blocks: er_visit_14d, er_visit_7d |

`all: logreg` with intervals (PR #142 data):

| Candidate | Target | Test ROC-AUC (95%) | Current (95%) | Candidate minus current (95%, paired) |
|---|---|---|---|---|
| all: logreg | er_visit_30d | 0.8698 (0.832 to 0.900) | 0.8559 (0.810 to 0.894) | -0.002 to 0.030 |
| all: logreg | care_need_90d | 0.7723 (0.748 to 0.797) | 0.7450 (0.723 to 0.769) | 0.013 to 0.041 |
| all: logreg | care_need_30d | 0.7466 (0.707 to 0.781) | 0.7163 (0.677 to 0.753) | 0.012 to 0.047 |
| all: logreg | care_need_7d | 0.7621 (0.686 to 0.838) | 0.7473 (0.671 to 0.830) | -0.018 to 0.047 |
| all: logreg | care_need_14d | 0.7285 (0.678 to 0.784) | 0.7061 (0.662 to 0.771) | 0.001 to 0.044 |
| all: logreg | er_visit_7d | 0.8714 (0.799 to 0.923) | 0.8600 (0.784 to 0.923) | -0.026 to 0.049 |
| all: logreg | er_visit_14d | 0.8383 (0.784 to 0.889) | 0.8165 (0.762 to 0.865) | -0.005 to 0.056 |

Which candidates each rule would promote on the PR #142 data, and why:

- `pair` (live default), live targets: none of the 13. Its pair check blocks every one (9 to 19 widened pairs); the
  three `all` tree candidates and `live: stacked` are also below the current ER model.
- Soft rule with the one-group fallback, live targets: one, `all: logreg`, the same as PR #142. The other twelve are
  blocked by the 0.03 cap on care_need_30d (and, for `all: lightgbm` and `all: ensemble`, insurance type) or by the ER AUC
  check (`live: stacked`).
- 7 and 14-day targets: both rules promote the same four, `all: logreg`, `all: stacked`, `all: selected` and
  `prior: logreg`, which are not below the live-input model on any horizon. The only bias dimension either rule can
  judge here is care_need_14d gender (pair rule, 27 and 41 test positives); none of the four widens it by more than
  0.01 (largest 0.0061, `prior: logreg`).

`all: logreg`'s ER model when it is actually judged (PR #142 data): the fallback now judges ER gender with the pair
rule. The gender AUC gap narrows, from 0.0278 for the current model (M 0.8393, not M 0.8671) to 0.0056 for
`all: logreg` (M 0.8665, not M 0.8721), a widening of -0.0223, so it passes. The other three ER dimensions still
cannot be judged at 58 test positives: only one group in each reaches 20 positives (poor archetype 25, age 80 and
over 25), and insurance types have 12 to 16 each.

### 3b. On 30,000 patients from the same generator (numbers in [gate-blind-spots-30k-2026-12-05.json](gate-blind-spots-30k-2026-12-05.json))

Same recipe on the larger cohort: 21,000 / 3,000 / 6,000 patients by `patient_time`, index date 2026-05-23 (the
generator's pinned clock gives the same date), `rearrange_outcomes` changed 264,365 of 528,984 encounters. The
candidates and the current model are retrained on this cohort, so these are not the PR #142 models scored on more
patients. The current model live training picks here is XGBoost for er_visit_30d, care_need_90d, care_need_14d and
er_visit_14d and logistic regression for the rest.

Live targets (30,000 patients):

| Candidate | Test ROC-AUC candidate (current), er_visit_30d / care_need_90d / care_need_30d | Pair (live default) | Soft + cap + minimum + one-group fallback |
|---|---|---|---|
| all: logreg | 0.8554 (0.8459) / 0.7546 (0.7460) / 0.7354 (0.7192) | blocks: bias blocks (6) | promotes |
| all: xgboost | 0.8532 (0.8459) / 0.7537 (0.7460) / 0.7294 (0.7192) | blocks: bias blocks (10) | promotes |
| all: lightgbm | 0.8534 (0.8459) / 0.7542 (0.7460) / 0.7249 (0.7192) | blocks: bias blocks (14) | promotes |
| all: ensemble | 0.8551 (0.8459) / 0.7545 (0.7460) / 0.7286 (0.7192) | blocks: bias blocks (13) | promotes |
| all: stacked | 0.8577 (0.8459) / 0.7575 (0.7460) / 0.7369 (0.7192) | blocks: bias blocks (6) | promotes |
| all: selected | 0.8577 (0.8459) / 0.7575 (0.7460) / 0.7369 (0.7192) | blocks: bias blocks (6) | promotes |
| prior: logreg | 0.8579 (0.8459) / 0.7554 (0.7460) / 0.7326 (0.7192) | blocks: bias blocks (7) | promotes |
| prior: xgboost | 0.8579 (0.8459) / 0.7549 (0.7460) / 0.7248 (0.7192) | blocks: bias blocks (9) | promotes |
| prior: lightgbm | 0.8566 (0.8459) / 0.7547 (0.7460) / 0.7293 (0.7192) | blocks: bias blocks (12) | promotes |
| prior: ensemble | 0.8584 (0.8459) / 0.7553 (0.7460) / 0.7282 (0.7192) | blocks: bias blocks (11) | promotes |
| prior: stacked | 0.8584 (0.8459) / 0.7578 (0.7460) / 0.7371 (0.7192) | blocks: bias blocks (7) | promotes |
| prior: selected | 0.8579 (0.8459) / 0.7578 (0.7460) / 0.7326 (0.7192) | blocks: bias blocks (7) | promotes |
| live: stacked | 0.8551 (0.8459) / 0.7480 (0.7460) / 0.7189 (0.7192) | blocks: AUC blocks: care_need_30d; bias blocks (2) | blocks: AUC blocks: care_need_30d |

7 and 14-day targets (30,000 patients):

| Candidate | Test ROC-AUC candidate (current), care_need_7d / care_need_14d / er_visit_7d / er_visit_14d | Pair (live default) | Soft + cap + minimum + one-group fallback |
|---|---|---|---|
| all: logreg | 0.7359 (0.7137) / 0.7306 (0.7051) / 0.8021 (0.8263) / 0.8542 (0.8219) | blocks: AUC blocks: er_visit_7d; bias blocks (12) | blocks: AUC blocks: er_visit_7d; bias blocks (6) |
| all: xgboost | 0.6795 (0.7137) / 0.7113 (0.7051) / 0.7962 (0.8263) / 0.8289 (0.8219) | blocks: AUC blocks: care_need_7d, er_visit_7d; bias blocks (21) | blocks: AUC blocks: care_need_7d, er_visit_7d; bias blocks (17) |
| all: lightgbm | 0.6622 (0.7137) / 0.7011 (0.7051) / 0.7754 (0.8263) / 0.8338 (0.8219) | blocks: AUC blocks: care_need_14d, care_need_7d, er_visit_7d; bias blocks (21) | blocks: AUC blocks: care_need_14d, care_need_7d, er_visit_7d; bias blocks (12) |
| all: ensemble | 0.6748 (0.7137) / 0.7090 (0.7051) / 0.7923 (0.8263) / 0.8352 (0.8219) | blocks: AUC blocks: care_need_7d, er_visit_7d; bias blocks (22) | blocks: AUC blocks: care_need_7d, er_visit_7d; bias blocks (14) |
| all: stacked | 0.7362 (0.7137) / 0.7263 (0.7051) / 0.8543 (0.8263) / 0.8559 (0.8219) | blocks: bias blocks (13) | blocks: bias blocks (9) |
| all: selected | 0.7359 (0.7137) / 0.7263 (0.7051) / 0.8021 (0.8263) / 0.8559 (0.8219) | blocks: AUC blocks: er_visit_7d; bias blocks (13) | blocks: AUC blocks: er_visit_7d; bias blocks (9) |
| prior: logreg | 0.7385 (0.7137) / 0.7277 (0.7051) / 0.8423 (0.8263) / 0.8466 (0.8219) | blocks: bias blocks (13) | blocks: bias blocks (7) |
| prior: xgboost | 0.7006 (0.7137) / 0.7192 (0.7051) / 0.8098 (0.8263) / 0.8330 (0.8219) | blocks: AUC blocks: care_need_7d, er_visit_7d; bias blocks (20) | blocks: AUC blocks: care_need_7d, er_visit_7d; bias blocks (11) |
| prior: lightgbm | 0.6672 (0.7137) / 0.7134 (0.7051) / 0.8200 (0.8263) / 0.8360 (0.8219) | blocks: AUC blocks: care_need_7d, er_visit_7d; bias blocks (19) | blocks: AUC blocks: care_need_7d, er_visit_7d; bias blocks (11) |
| prior: ensemble | 0.6869 (0.7137) / 0.7186 (0.7051) / 0.8184 (0.8263) / 0.8372 (0.8219) | blocks: AUC blocks: care_need_7d, er_visit_7d; bias blocks (20) | blocks: AUC blocks: care_need_7d, er_visit_7d; bias blocks (13) |
| prior: stacked | 0.7334 (0.7137) / 0.7288 (0.7051) / 0.8454 (0.8263) / 0.8567 (0.8219) | blocks: bias blocks (11) | blocks: bias blocks (6) |
| prior: selected | 0.7385 (0.7137) / 0.7192 (0.7051) / 0.8454 (0.8263) / 0.8360 (0.8219) | blocks: bias blocks (21) | blocks: bias blocks (11) |
| live: stacked | 0.7252 (0.7137) / 0.7126 (0.7051) / 0.8404 (0.8263) / 0.8473 (0.8219) | blocks: bias blocks (11) | blocks: bias blocks (6) |

`all: logreg` with intervals (30,000 patients):

| Candidate | Target | Test ROC-AUC (95%) | Current (95%) | Candidate minus current (95%, paired) |
|---|---|---|---|---|
| all: logreg | er_visit_30d | 0.8554 (0.836 to 0.874) | 0.8459 (0.824 to 0.865) | -0.004 to 0.022 |
| all: logreg | care_need_90d | 0.7546 (0.737 to 0.772) | 0.7460 (0.729 to 0.761) | 0.001 to 0.015 |
| all: logreg | care_need_30d | 0.7354 (0.711 to 0.760) | 0.7192 (0.696 to 0.746) | 0.009 to 0.026 |
| all: logreg | care_need_7d | 0.7359 (0.691 to 0.786) | 0.7137 (0.670 to 0.760) | 0.002 to 0.042 |
| all: logreg | care_need_14d | 0.7306 (0.701 to 0.764) | 0.7051 (0.679 to 0.738) | 0.005 to 0.047 |
| all: logreg | er_visit_7d | 0.8021 (0.736 to 0.872) | 0.8263 (0.780 to 0.869) | -0.063 to 0.021 |
| all: logreg | er_visit_14d | 0.8542 (0.832 to 0.883) | 0.8219 (0.788 to 0.852) | 0.008 to 0.062 |

Ceiling (planted rule's own risk on the test patients) and current model:

| Target | Test positives | Ceiling (95%) | Current model | Current test ROC-AUC (95%) |
|---|---|---|---|---|
| er_visit_30d | 193 | 0.8725 (0.853 to 0.893) | xgboost | 0.8459 (0.824 to 0.865) |
| care_need_90d | 1060 | 0.7646 (0.749 to 0.782) | xgboost | 0.7460 (0.729 to 0.761) |
| care_need_30d | 408 | 0.7402 (0.719 to 0.765) | logreg | 0.7192 (0.696 to 0.746) |
| care_need_7d | 101 | 0.7463 (0.704 to 0.784) | logreg | 0.7137 (0.670 to 0.760) |
| care_need_14d | 204 | 0.7322 (0.701 to 0.759) | xgboost | 0.7051 (0.679 to 0.738) |
| er_visit_7d | 49 | 0.8888 (0.857 to 0.916) | logreg | 0.8263 (0.780 to 0.869) |
| er_visit_14d | 95 | 0.8679 (0.843 to 0.891) | xgboost | 0.8219 (0.788 to 0.852) |

Which candidates each rule would promote on 30,000 patients, and why:

- `pair` (live default): none of the 13, on either target group. Its pair check blocks every one (2 to 14 widened
  pairs on the live targets, 11 to 22 on the 7 and 14-day targets); `live: stacked` is also below the current
  care_need_30d model (0.7189 against 0.7192), and eight candidates are below the current model on er_visit_7d.
- Soft rule with the one-group fallback, live targets: 12 of 13, every candidate except `live: stacked` (AUC check
  on care_need_30d). Every bias dimension of every live target is judged by the soft rule itself (no fallback), and
  the largest judged widening of any of the 12 is 0.019 (`all: lightgbm`, care_need_30d insurance type), under the
  0.03 cap; no 95% interval lies wholly above 0.01.
- Soft rule, 7 and 14-day targets: none of the 13. Every candidate is blocked by the pair rule on dimensions with
  only one group at 30 positives, mostly insurance type on care_need_7d and er_visit_14d (113 fallback blocks across
  all candidates, none from an interval). Without the one-group fallback (the rule as PR #142 left it), two of them,
  `prior: logreg` and `prior: stacked`, would have been promoted here with those dimensions unjudged; this is the
  blind spot section 1 closes.

`all: logreg`'s ER model when it is actually judged, on 30,000 patients (193 ER test positives): all four ER
dimensions are judged by the soft rule, and every largest gap narrows against the current model: adherence
archetype 0.0449 to 0.0433, age band 0.1403 to 0.1339, gender 0.0105 to 0.0100, insurance type 0.0867 to 0.0568
(95% intervals of the widening all reach below 0, the highest upper end 0.056 on age band). It passes. Its ER test
ROC-AUC is 0.8554 against the current 0.8459 (paired difference -0.004 to 0.022, so not a clear gain), and it is
above the current model on care_need_90d and care_need_30d with intervals above 0. On the 7 and 14-day targets it
is blocked: below the current model on er_visit_7d (0.8021 against 0.8263) and six pair-rule widenings on care_need_7d
and er_visit_14d.

## Summary

- Section 1: the soft rule's fallback now covers a dimension with one comparable group at the minimum; the live
  `pair` default is byte-identical.
- Section 2: a larger cohort (30,000 patients, same generator, same split) lets the bias check judge 25 of 28
  dimension-target pairs, against 8 under PR #142's rule on its data; er_visit_7d stays thin (gender only).
- Section 3: `pair` promotes nothing on either cohort. The soft rule promotes `all: logreg` on PR #142's data and 12
  of 13 candidates on the live targets at 30,000 patients, and nothing on the 7 and 14-day targets there.
  `all: logreg`'s ER model passes when judged, on both cohorts.

## Not done, and open questions for the owner

- Nothing is promoted or served; no model, threshold, selection or gate default changed. The live default stays
  `pair`. Candidate models from these runs were not saved as bundles (no `--model-dir`).
- Which rule should decide stays the owner's call. On PR #142's data the one-group fallback changed no decision;
  see section 3b for the larger cohort.
- Serving builds only `FEATURE_COLS` on main, so the `prior` and `all` candidates (including `all: logreg`) cannot be
  scored correctly until serving computes the history and trend inputs (separate work, PR for day5/servable-inputs).
- The 30,000-patient cohort is a new local cohort from the same generator: its candidates are retrained on it with
  the same recipe, so its numbers are not the PR #142 models scored on more patients. It is a local scratch
  database and is not kept.
- In a dimension with two or more comparable groups at the 30-positive minimum, a group under the minimum is
  judged by neither rule (PR #140 design, unchanged here).
- A one-group dimension now gets two `not_judged` notes ("no gap to compare" and which rule judged it); on this date the
  first was kept because an existing test read it. Since 2026-12-06 it gets one note, which rule judged it (or that neither
  did); the saved runs on this page were written before that and still show both.
