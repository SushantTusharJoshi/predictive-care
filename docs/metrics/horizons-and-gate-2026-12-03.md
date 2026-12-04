# 7 and 14-day horizons, missed appointments and the gate rule (2026-12-03)

> Demo on synthetic data. Not clinically validated.

Candidate work only. The live model, its targets, thresholds, model selection and the promotion gate's default are
unchanged: `python -m app.ml.train` still trains `app.ml.train.TARGETS` on `FEATURE_COLS`, no model file was
written, and the softer gate rule below runs only when `PROMOTION_BIAS_RULE=max_gap_interval` is set. Command:
`backend/scripts/horizons_gate_experiment.py` (modes `horizons`, `missed`, `gate`). Numbers are copied from the json
files next to this page.

Local setup, the same as [fr-3-1-4-features.md](fr-3-1-4-features.md) (PR #118): a copy of that run's local
Postgres 16 database (10,000 patients from `generate_fallback(10000)` with the generator's clock pinned to
2026-08-21, then `rearrange_outcomes` unchanged, seed 20261127), the live time split 70/10/20 (7,000 / 1,000 / 2,000
patients by `patient_time`). Selection and calibration use the calibration (validation) slice only, with the live
rule (best calibration-slice ROC-AUC, then isotonic or sigmoid by cross-validated Brier). In steps 1 and 2 the test slice
is read once, for the report; nothing on it feeds selection or calibration. Step 3 then scores the same test slice
for every gate decision, as the live gate does. Every interval is a 95% patient bootstrap (200 rounds) over the
slice it describes (calibration-slice intervals over calibration patients, the rest over test patients); "after
minus before" is paired on the same resampled patients. The ceiling is the planted rule's own risk (`rearrange_outcomes.planted_risk`, from
the pre-index inputs the rule read) scored on the test patients with no training.

## 1. The 7 and 14-day targets (FR-3.1.1)

Numbers in [horizons-2026-12-03.json](horizons-2026-12-03.json). Index date 2026-05-23 (`as_of` 2026-08-21), live
`FEATURE_COLS` (17 inputs), the label definitions of `app.ml.horizons` (ER, inpatient or urgent care, or ER only, in
`[index, index + 7 or 14 days)`), unchanged.

| Target | Positives (train / calibration / test) | Ceiling ROC-AUC (95% CI) | Selected on calibration | Selected test ROC-AUC (95% CI) |
|---|---|---|---|---|
| care_need_7d | 157 / 18 / 30 | 0.796 (0.732 to 0.859) | logistic regression, sigmoid | 0.747 (0.671 to 0.830) |
| care_need_14d | 310 / 45 / 68 | 0.749 (0.713 to 0.798) | logistic regression, isotonic | 0.706 (0.662 to 0.771) |
| er_visit_7d | 80 / 9 / 19 | 0.909 (0.856 to 0.951) | logistic regression, skipped | 0.860 (0.784 to 0.923) |
| er_visit_14d | 158 / 21 / 36 | 0.886 (0.848 to 0.921) | logistic regression, isotonic | 0.817 (0.762 to 0.865) |

What this shows:

- Every horizon beats chance with the whole interval above 0.5. The selected model is 0.04 to 0.07 below the
  ceiling on every horizon, inside the ceiling's interval for the 7-day targets.
- Positives are few: 9 to 45 on the calibration slice and 19 to 68 on test, so the intervals are 0.10 to 0.16 wide.
  `er_visit_7d` has 9 calibration positives, under the 10 calibration needs (`MIN_CLASS_FOR_CALIBRATION`), so it
  was not calibrated: its scores rank patients but are not probabilities.
- The logistic baseline won selection on all four, and it is also the best on test for all four.
- Isotonic calibration cost ranking again (see PR #118's finding): `care_need_14d` 0.722 raw, 0.706 calibrated
  with 12 distinct test scores; `er_visit_14d` 0.823 raw, 0.817 calibrated with 25.

Target `care_need_7d` (ceiling 0.796)

| Candidate | Calibration AUC (95% CI) | Test AUC (95% CI) |
|---|---|---|
| logistic regression | 0.710 (0.590 to 0.818) | 0.747 (0.671 to 0.830) |
| XGBoost | 0.635 (0.515 to 0.751) | 0.685 (0.593 to 0.784) |
| LightGBM | 0.620 (0.508 to 0.738) | 0.695 (0.613 to 0.787) |
| ensemble | 0.630 (0.516 to 0.746) | 0.696 (0.611 to 0.791) |
| selected, calibrated | logistic regression, sigmoid | 0.747 (0.671 to 0.830) |

Distinct test scores after calibration: 2000; raw test AUC of the selected candidate 0.747.

Target `care_need_14d` (ceiling 0.749)

| Candidate | Calibration AUC (95% CI) | Test AUC (95% CI) |
|---|---|---|
| logistic regression | 0.721 (0.657 to 0.783) | 0.722 (0.674 to 0.783) |
| XGBoost | 0.675 (0.610 to 0.739) | 0.664 (0.602 to 0.729) |
| LightGBM | 0.683 (0.620 to 0.750) | 0.672 (0.619 to 0.730) |
| ensemble | 0.681 (0.620 to 0.749) | 0.671 (0.614 to 0.733) |
| selected, calibrated | logistic regression, isotonic | 0.706 (0.662 to 0.771) |

Distinct test scores after calibration: 12; raw test AUC of the selected candidate 0.722.

Target `er_visit_7d` (ceiling 0.909)

| Candidate | Calibration AUC (95% CI) | Test AUC (95% CI) |
|---|---|---|
| logistic regression | 0.852 (0.779 to 0.921) | 0.860 (0.784 to 0.923) |
| XGBoost | 0.687 (0.537 to 0.806) | 0.805 (0.726 to 0.872) |
| LightGBM | 0.713 (0.570 to 0.845) | 0.791 (0.713 to 0.861) |
| ensemble | 0.709 (0.570 to 0.822) | 0.805 (0.726 to 0.875) |
| selected, calibrated | logistic regression, skipped | 0.860 (0.784 to 0.923) |

Distinct test scores after calibration: 1997; raw test AUC of the selected candidate 0.860.

Target `er_visit_14d` (ceiling 0.886)

| Candidate | Calibration AUC (95% CI) | Test AUC (95% CI) |
|---|---|---|
| logistic regression | 0.837 (0.762 to 0.901) | 0.823 (0.760 to 0.872) |
| XGBoost | 0.736 (0.623 to 0.826) | 0.756 (0.685 to 0.826) |
| LightGBM | 0.719 (0.603 to 0.810) | 0.750 (0.668 to 0.827) |
| ensemble | 0.731 (0.615 to 0.824) | 0.756 (0.679 to 0.827) |
| selected, calibrated | logistic regression, isotonic | 0.817 (0.762 to 0.865) |

Distinct test scores after calibration: 25; raw test AUC of the selected candidate 0.823.

## 2. Missed appointments in the 90 days before the index date (FR-3.1.4)

Numbers in [missed-2026-12-03.json](missed-2026-12-03.json). `missed_appts_90d` (PR #122) counts the booked visits
with status `missed` in `appointment_history` in `[index - 90 days, index)`. That table is written only by the
simulated clinic (`app.sim.clinic`), and only for simulated days after the data's end. On the PR #118 database
(index 2026-05-23, data end 2026-08-21) no patient has a row in the window, so the input would be 0 for everyone.

So this step used a second copy of the same database (`CREATE DATABASE ... TEMPLATE`), on which the simulated clinic
ran unchanged, `python -m app.sim.clinic catchup --to 2026-12-02` (seed 20261202, default drift, 103 days from
2026-08-22). The original copy, used by steps 1 and 3's history set, was not touched. On the simulated copy the
latest encounter is 2026-12-02, so `load_postgres` puts the index date at 2026-09-03. These are different
outcomes and a different index date from step 1 and PR #118: the label windows are wholly simulated days, the
outcomes come from `app.sim.truth`, and the numbers compare only with each other.

Who has the input (coverage in the json):

| | Train | Calibration | Test |
|---|---|---|---|
| Patients | 7,000 | 1,000 | 2,000 |
| With an appointment row in the window | 544 | 68 | 110 |
| With a missed appointment in the window | 78 | 12 | 17 |
| Missed appointments in the window | 79 | 12 | 18 |

- Window: `[2026-06-05, 2026-09-03)`. Appointment rows exist from 2026-08-22 only, so 12 of its 90 days have any
  history (2026-08-22 to 2026-09-02); for the other 78 days every patient reads 0.
- Patients: only the simulated clinic's cohort gets appointments (patients of the original ingest, not sign-ups,
  with a dose report in the 365 days before 2026-08-22, not created by staff). Through 2026-12-02, 4,476 patients
  have any appointment row (6,872 rows, 1,192 missed). In the window, 1.1% of training patients have a missed visit.
- The whole window is covered only once the clinic has simulated at least 90 days before the index date, which
  with this index rule means 180 days of simulation (from about 2027-02-18 at one day a day).

Target `er_visit_30d`: ceiling 0.858 (0.815 to 0.894); positives 364 / 41 / 65 (train / calibration / test); `missed_appts_90d` alone on the training slice: ROC-AUC 0.500

| Candidate | Calibration AUC before | Test AUC before (95% CI) | Calibration AUC after | Test AUC after (95% CI) | After minus before (95% CI) |
|---|---|---|---|---|---|
| logistic regression | 0.864 | 0.844 (0.800 to 0.887) | 0.864 | 0.844 (0.800 to 0.886) | -0.0007 to -0.0001 |
| XGBoost | 0.857 | 0.832 (0.784 to 0.873) | 0.853 | 0.822 (0.770 to 0.865) | -0.0236 to 0.0010 |
| LightGBM | 0.835 | 0.819 (0.774 to 0.864) | 0.846 | 0.818 (0.768 to 0.859) | -0.0119 to 0.0121 |
| ensemble | 0.847 | 0.828 (0.780 to 0.871) | 0.851 | 0.822 (0.770 to 0.866) | -0.0136 to 0.0014 |
| selected, calibrated | logistic regression, sigmoid | 0.844 (0.800 to 0.887) | logistic regression, sigmoid | 0.844 (0.800 to 0.886) | -0.0007 to -0.0001 |

Target `care_need_90d`: ceiling 0.730 (0.705 to 0.755); positives 1807 / 225 / 385 (train / calibration / test); `missed_appts_90d` alone on the training slice: ROC-AUC 0.500

| Candidate | Calibration AUC before | Test AUC before (95% CI) | Calibration AUC after | Test AUC after (95% CI) | After minus before (95% CI) |
|---|---|---|---|---|---|
| logistic regression | 0.747 | 0.716 (0.689 to 0.744) | 0.747 | 0.716 (0.689 to 0.744) | -0.0008 to 0.0005 |
| XGBoost | 0.753 | 0.705 (0.678 to 0.731) | 0.751 | 0.707 (0.681 to 0.732) | -0.0035 to 0.0066 |
| LightGBM | 0.749 | 0.708 (0.683 to 0.734) | 0.750 | 0.705 (0.680 to 0.732) | -0.0089 to 0.0026 |
| ensemble | 0.751 | 0.707 (0.681 to 0.731) | 0.751 | 0.707 (0.681 to 0.733) | -0.0042 to 0.0032 |
| selected, calibrated | XGBoost, sigmoid | 0.705 (0.678 to 0.731) | XGBoost, sigmoid | 0.707 (0.681 to 0.732) | -0.0035 to 0.0066 |

Target `care_need_30d`: ceiling 0.709 (0.664 to 0.750); positives 705 / 86 / 135 (train / calibration / test); `missed_appts_90d` alone on the training slice: ROC-AUC 0.500

| Candidate | Calibration AUC before | Test AUC before (95% CI) | Calibration AUC after | Test AUC after (95% CI) | After minus before (95% CI) |
|---|---|---|---|---|---|
| logistic regression | 0.732 | 0.710 (0.662 to 0.758) | 0.732 | 0.710 (0.661 to 0.757) | -0.0010 to -0.0002 |
| XGBoost | 0.701 | 0.675 (0.627 to 0.719) | 0.709 | 0.675 (0.630 to 0.718) | -0.0108 to 0.0137 |
| LightGBM | 0.701 | 0.677 (0.628 to 0.721) | 0.693 | 0.671 (0.622 to 0.719) | -0.0185 to 0.0103 |
| ensemble | 0.704 | 0.678 (0.630 to 0.723) | 0.703 | 0.674 (0.626 to 0.722) | -0.0117 to 0.0046 |
| selected, calibrated | logistic regression, sigmoid | 0.710 (0.662 to 0.758) | logistic regression, sigmoid | 0.710 (0.661 to 0.757) | -0.0010 to -0.0002 |

What this shows:

- For the ER model, adding `missed_appts_90d` changes nothing measurable: the selected model (logistic regression
  both times) moves from 0.844 to 0.844, a paired difference of -0.0007 to -0.0001. That interval excludes zero
  but is below 0.001 in size. The tree candidates' intervals all include zero.
- The same holds for both care-need targets. On its own the input has training-slice ROC-AUC 0.500 for every
  target: with 78 of 7,000 training patients non-zero there is almost nothing to learn from yet.
- Against the ceiling here: the selected ER model is 0.014 below it, care_need_90d about 0.023 below, and
  care_need_30d at it (0.710 against 0.709).
- LightGBM refits on this machine are not bit-identical from run to run (up to 0.007 test ROC-AUC between the
  `missed` and `gate` runs, ER after the new input: 0.818 and 0.825); logistic regression and XGBoost repeat exactly.

## 3. The promotion gate's bias rule: today's and a softer one

Numbers in [gate-2026-12-03.json](gate-2026-12-03.json) (step 2's candidates) and
[gate-history-2026-12-03.json](gate-history-2026-12-03.json) (PR #118's history inputs, `prior_er_12m`,
`prior_acute_12m`, `severity_index`, on the original copy, index 2026-05-23; added because step 2's input changes
almost nothing, so its candidates cannot show where the rules differ).

Both rules run through the real `app.ml.retrain.promotion_gate` on the test slice, with the same AUC check (no
target's test ROC-AUC below the current model's, since no target used override labels). The current model per
target is what the live rule selects before the new input (selected candidate, calibrated). Each candidate is one
algorithm with the new input for all three targets, or the model the live rule selects after it.

- Today's rule (`pair`, the default): for every pair of groups with a stable AUC (20 positives and 20 negatives)
  in a dimension (archetype, age band, gender, insurance type), the candidate's AUC gap may not be wider than the
  current model's by more than 0.01, on the point estimate.
- Softer rule (`max_gap_interval`): per dimension, the largest gap between its stable groups, candidate minus
  current, with a paired 95% bootstrap interval (200 rounds, both models on the same resampled test patients). It
  blocks only when the whole interval is above 0.01. "Excludes 0.01" is read as "lies wholly above 0.01": an
  interval wholly below 0.01 means the gap did not widen, which is no reason to block.

Step 2's candidates (missed appointments), current model: logistic regression (ER), XGBoost (care_need_90d),
logistic regression (care_need_30d):

| Candidate | Test ROC-AUC, ER / care_need_90d / care_need_30d (current model) | AUC check | Today's bias check | Softer bias check | Today promotes | Softer promotes |
|---|---|---|---|---|---|---|
| after logreg | 0.8435 (0.8439) / 0.7161 (0.7045) / 0.7095 (0.7101) | blocks: care_need_30d, er_visit_30d | blocks: 5 pairs, largest widening 0.027 | passes | no | no |
| after xgboost | 0.8215 (0.8439) / 0.7066 (0.7045) / 0.6750 (0.7101) | blocks: care_need_30d, er_visit_30d | blocks: 10 pairs, largest widening 0.057 | passes | no | no |
| after lightgbm | 0.8251 (0.8439) / 0.7052 (0.7045) / 0.6708 (0.7101) | blocks: care_need_30d, er_visit_30d | blocks: 11 pairs, largest widening 0.037 | passes | no | no |
| after ensemble | 0.8252 (0.8439) / 0.7067 (0.7045) / 0.6743 (0.7101) | blocks: care_need_30d, er_visit_30d | blocks: 9 pairs, largest widening 0.046 | passes | no | no |
| after selected | 0.8435 (0.8439) / 0.7066 (0.7045) / 0.7095 (0.7101) | blocks: care_need_30d, er_visit_30d | blocks: 4 pairs, largest widening 0.017 | passes | no | no |

PR #118's history inputs, current model: logistic regression (ER), LightGBM (care_need_90d), logistic regression
(care_need_30d):

| Candidate | Test ROC-AUC, ER / care_need_90d / care_need_30d (current model) | AUC check | Today's bias check | Softer bias check | Today promotes | Softer promotes |
|---|---|---|---|---|---|---|
| after logreg | 0.8850 (0.8559) / 0.7724 (0.7450) / 0.7510 (0.7163) | passes | blocks: 19 pairs, largest widening 0.060 | passes | no | yes |
| after xgboost | 0.8559 (0.8559) / 0.7608 (0.7450) / 0.7295 (0.7163) | blocks: er_visit_30d | blocks: 14 pairs, largest widening 0.150 | passes | no | no |
| after lightgbm | 0.8607 (0.8559) / 0.7582 (0.7450) / 0.7316 (0.7163) | passes | blocks: 14 pairs, largest widening 0.133 | passes | no | yes |
| after ensemble | 0.8598 (0.8559) / 0.7606 (0.7450) / 0.7329 (0.7163) | passes | blocks: 15 pairs, largest widening 0.142 | passes | no | yes |
| after selected | 0.8607 (0.8559) / 0.7582 (0.7450) / 0.7329 (0.7163) | passes | blocks: 14 pairs, largest widening 0.142 | passes | no | yes |

Which candidates each rule would promote, and why:

- Today's rule promotes none of the ten. Its bias check blocks every one, including the history-input logistic
  model that is better on every target (0.885 against 0.856, 0.772 against 0.745, 0.751 against 0.716): it has 19
  group pairs whose gap widened by more than 0.01, the largest 0.060 (care_need_90d, age 45 to 64 against 65 to
  79, and care_need_30d, 45 to 64 against 80 and over). With 4 dimensions, up to 5 groups each and 3 targets there are dozens of pairs, and at these group sizes
  a 0.01 move in one pair's gap is well inside the noise, so almost any change trips it.
- The softer rule's bias check passes all ten, and it promotes four: the history-input logistic regression,
  LightGBM, ensemble and selected models, the ones whose test ROC-AUC is not below the current model's on any
  target. History-input XGBoost ties the current ER model to four places (0.8559) and is below it unrounded, so the
  AUC check blocks it. Step 2's five candidates are all blocked by the AUC check under both rules (ER and
  care_need_30d test ROC-AUC 0.0004 to 0.039 lower).
- The softer rule as specified never blocks at this sample size. Its intervals are 0.04 to 0.25 wide on the history
  set, and the highest lower end in either set is -0.0004. It passed the largest widening seen, care_need_30d by
  age band for history-input XGBoost: the largest gap grows from 0.069 to 0.175 (by 0.106), interval -0.033 to
  0.213. The bootstrap max of several noisy group AUCs is also biased upward; both models share that bias, so
  their difference partly cancels it, but not exactly.

So neither rule separates real widening from noise on a 2,000-patient test slice: today's blocks everything and
the softer one blocks nothing. Options for the owner (none implemented): require the softer rule's point widening
to stay under a larger bound as well (for example 0.05), compare only dimensions whose groups are large enough for
a narrow interval, or score the gate on a bigger held-out slice.

The setting: `PROMOTION_BIAS_RULE` (environment), `pair` by default; `max_gap_interval` turns on the softer rule.
Any other value, or none, keeps `pair` (`app.ml.retrain.bias_rule`); a rule passed to `promotion_gate` in code
must be one of the two (anything else raises). `promotion_gate` records the rule it used as `bias_rule` in
`promotion`, and under the softer rule lists in `not_judged` any dimension for which no bootstrap round kept two
groups with both classes (such a dimension does not block). Tests: `backend/tests/test_bias_rule.py` (default and typo keep `pair`; a large clear
widening still blocks under the softer rule; a widening just over 0.01 with a wide interval blocks today and passes
the softer rule; the AUC check is the same under both; the interval is seeded and paired; a group that loses a
class in a resample is skipped; a dimension with one stable group is not compared). The existing gate tests in
`test_override_labels.py` pass unchanged, now with `PROMOTION_BIAS_RULE` cleared for them so a shell setting cannot
switch their rule.

## 4. The softer rule with a point cap and a group minimum (2026-12-04)

Following the options above, the softer rule (still off unless `PROMOTION_BIAS_RULE=max_gap_interval`) now also
blocks when a dimension's point widening is above `PROMOTION_BIAS_POINT_CAP` (default 0.03), and leaves out of the
decision any group with fewer than `PROMOTION_BIAS_MIN_POSITIVES` positives in the test slice (default 30), listing
it in `too_small_to_judge`. A typo in either setting keeps its default. The default `pair` rule reads neither, and
`backend/tests/test_bias_rule_limits.py` pins its output byte for byte against what main gave before.

Re-scored from the saved files above, nothing retrained. The point cap is applied to the saved per-dimension
widenings exactly. The group minimum is not: the saved files keep each dimension's largest gap but not each group's
positives, so this table cannot tell which groups would be left out. Each block below is a care_need_30d age-band
gap, a target with 124 test positives over up to five age bands, so some of those groups may well have fewer than
30, and the minimum could lift those blocks. Settling it needs a rerun of `scripts/horizons_gate_experiment.py gate`,
which retrains.

| Set, candidate | Largest point widening (target, dimension) | Above 0.03 | AUC check | Softer rule before | With the cap |
|---|---|---|---|---|---|
| missed appointments, after logreg | 0.024 (care_need_90d, insurance type) | no | blocks | no | no |
| missed appointments, after xgboost | 0.006 (care_need_90d, insurance type) | no | blocks | no | no |
| missed appointments, after lightgbm | 0.002 (care_need_30d, archetype) | no | blocks | no | no |
| missed appointments, after ensemble | 0.004 (care_need_90d, archetype) | no | blocks | no | no |
| missed appointments, after selected | 0.006 (care_need_90d, insurance type) | no | blocks | no | no |
| history inputs, after logreg | 0.028 (care_need_30d, age band) | no | passes | yes | yes |
| history inputs, after xgboost | 0.106 (care_need_30d, age band) | yes | blocks | no | no |
| history inputs, after lightgbm | 0.099 (care_need_30d, age band) | yes | passes | yes | no |
| history inputs, after ensemble | 0.104 (care_need_30d, age band) | yes | passes | yes | no |
| history inputs, after selected | 0.104 (care_need_30d, age band) | yes | passes | yes | no |

With the cap the softer rule promotes one of the ten (the history-input logistic regression, better on every
target, largest widening 0.028) instead of four; today's rule promotes none. No interval lies wholly above 0.01 in
either set, so every block here comes from the cap. Today's gate stays live; nothing here changes it.

## Not done

- No horizon is served, and no model, threshold, selection or gate default changed.
- The UCI benchmark has no appointment history, so step 2 has no real-data counterpart.
- Every run here used LightGBM and XGBoost with an existing libomp from the local Anaconda install
  (`DYLD_FALLBACK_LIBRARY_PATH`), since Homebrew's libomp is not installed here; nothing was installed.
