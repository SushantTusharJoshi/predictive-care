# Retrain candidates: trend inputs, every target, a stacked model and the gate (2026-12-05)

> Demo on synthetic data. Not clinically validated.

Candidate work only. The live model, its targets, thresholds, model selection and the promotion gate's default
(`pair`) are unchanged: `python -m app.ml.train` still trains `app.ml.train.TARGETS` on `FEATURE_COLS`, and nothing
here writes `current.json` or `metrics.json`.

## 1. FR-3.1.2 / NFR-4.2.2 trend inputs (candidates only)

Code: `app.ml.train.TREND_FEATURE_COLS`, `trend_features` (pure, from data frames) and `load_trends` (Postgres).
Every input reads only rows dated strictly before the index date; the Postgres queries filter the same way. None is
in `FEATURE_COLS`, so training, serving and drift are unchanged.

| Input | Definition |
|---|---|
| `same_group_visits_12m` | Visits in the 365 days before the index date whose chief complaint names a condition group the patient was diagnosed with before it: shortness of breath for respiratory (COPD, asthma), chest pain for cardiovascular (hypertension, atrial fibrillation, heart failure), lab review for metabolic and renal (type 2 diabetes, CKD). The generator's other complaints name no group. |
| `index_season` | Season of the index date: 0 winter (December to February), 1 spring, 2 summer, 3 autumn. |
| `acute_same_season_last_year` | ER, inpatient or urgent care visits in the same 90 days one year earlier, `[index - 365, index - 275)`: the label window's season last year, per patient. |
| `days_since_surgery` | Days since the latest encounter of type `surgery` or whose chief complaint mentions surgery or post-op, capped at 730 (none: 730). |
| `hba1c_slope`, `creatinine_slope` | Least-squares slope per 30 days over the patient's last 3 results before the index date; 0 with fewer than 2 results or all on one day. |
| `sbp_30d`, `sbp_60d`, `sbp_90d`, `hr_30d`, `hr_60d`, `hr_90d` | Mean systolic blood pressure and heart rate in the 30, 60 and 90 days before the index date; with no reading in the window, the patient's mean over all earlier readings, then the live defaults (120, 75). |

What the data allows, said plainly:

- `index_season` is the same for every patient in one training frame, because the live split uses one index date
  for everyone (`load_postgres`). It can only matter across retrains run in different seasons; the patient-level
  seasonality input is `acute_same_season_last_year`.
- `days_since_surgery` is 730 for every patient here: no data path writes a surgical encounter today (the
  generator's types are office visit, telehealth, ER and urgent care; HL7 ADT maps only the E, I and O classes; the
  visit form has no surgical type). It starts to vary only when such rows exist.
- Encounters carry no diagnosis code, so "same condition" is read from the chief complaint. The generator draws
  complaints at random, independent of the patient.

Leakage check: `backend/tests/test_trend_features.py` rebuilds the inputs after adding encounters, diagnoses, labs
and vitals on and after the index date and requires an identical frame; a deliberately leaky builder (systolic
blood pressure averaged through index + 30 days) fails that check, which proves it can fail.

## 2. Every candidate on every target (FR-3.1.1, FR-3.1.3, FR-3.1.4, NFR-4.1.1, NFR-4.1.3)

Command: `backend/scripts/retrain_candidates_experiment.py train`; numbers in
[retrain-train-2026-12-05.json](retrain-train-2026-12-05.json).

Local setup, the same as [horizons-and-gate-2026-12-03.md](horizons-and-gate-2026-12-03.md) (PR #126) and
[next-illness-and-gate-2026-12-04.md](next-illness-and-gate-2026-12-04.md) (PR #136): a copy of that run's local
Postgres 16 data (10,000 patients from `generate_fallback(10000)` with the generator's clock pinned to 2026-08-21,
then `rearrange_outcomes` unchanged, seed 20261127), the live time split 70/10/20 (7,000 / 1,000 / 2,000 patients by
`patient_time`), index date 2026-05-23. The generator, the planted rule, the labels and the split are unchanged.

- Targets: the live `er_visit_30d`, `care_need_30d`, `care_need_90d` and the 7 and 14-day candidates of
  `app.ml.horizons` (same label definitions, shorter windows).
- Input sets: `live` (the 17 `FEATURE_COLS`), `prior` (+ `prior_er_12m`, `prior_acute_12m`, `severity_index` from PR
  #118 and `missed_appts_90d` from PR #122) and `all` (+ the 12 trend inputs of section 1).
- Candidates: the four live ones (logistic regression, XGBoost, LightGBM, the fixed log-odds average of the two trees)
  and the stacked meta-learner (`app.ml.train.fit_stacked`): a logistic regression on the three members' out-of-fold
  log-odds from 5 folds of the training slice, so its weights say how well each member predicted outcomes it had not
  seen. Reading "weighted by validation confidence" this way keeps the calibration (validation) slice clean for
  choosing between candidates and for calibration; weights fitted on that slice would make the stacked model look
  better there than it is. `fit_candidates`, and so live training and selection, does not include it.
- Selection: the live rule, best ROC-AUC on the calibration slice, ties to the simpler candidate, then isotonic or
  sigmoid calibration chosen there. The test slice is read once, for this report. Every interval is a 95% patient
  bootstrap (200 rounds) over the slice it describes; "minus" rows are paired on the same resampled test patients.
- The ceiling is the planted rule's own risk (`rearrange_outcomes.planted_risk`) scored on the test patients with
  no training.
- `missed_appts_90d` is 0 for every patient in this copy: the simulated clinic never ran on it, so it has no
  `appointment_history` (PR #126 section 2 has the simulated copy, where 1.1% of training patients have a missed
  visit in the window). So `prior` here adds the three history inputs only.

Summary (selected model: picked on the calibration slice, calibrated, then scored on test):

| Target | Positives (train / calibration / test) | Ceiling ROC-AUC (95% CI) | Validation winner, live / prior / all | Selected test ROC-AUC, live | prior | all (95% CI) | All minus live, selected (95% CI) | All minus prior, selected (95% CI) |
|---|---|---|---|---|---|---|---|---|
| er_visit_30d | 357 / 44 / 58 | 0.895 (0.863 to 0.920) | logistic regression / stacked / logistic regression | 0.856 | 0.877 | 0.870 (0.832 to 0.900) | -0.002 to 0.030 | -0.020 to 0.005 |
| care_need_90d | 1686 / 235 / 352 | 0.771 (0.745 to 0.796) | stacked / stacked / ensemble | 0.758 | 0.767 | 0.759 (0.733 to 0.782) | -0.013 to 0.012 | -0.018 to -0.001 |
| care_need_30d | 682 / 89 / 124 | 0.750 (0.712 to 0.784) | stacked / stacked / stacked | 0.720 | 0.752 | 0.751 (0.712 to 0.786) | 0.010 to 0.051 | -0.010 to 0.008 |
| care_need_7d | 157 / 18 / 30 | 0.796 (0.732 to 0.859) | logistic regression / stacked / logistic regression | 0.747 | 0.747 | 0.762 (0.686 to 0.838) | -0.018 to 0.047 | -0.010 to 0.045 |
| care_need_14d | 310 / 45 / 68 | 0.749 (0.713 to 0.798) | logistic regression / stacked / logistic regression | 0.706 | 0.736 | 0.729 (0.678 to 0.784) | 0.001 to 0.044 | -0.019 to 0.003 |
| er_visit_7d | 80 / 9 / 19 | 0.909 (0.856 to 0.951) | logistic regression / stacked / logistic regression | 0.860 | 0.872 | 0.871 (0.799 to 0.923) | -0.026 to 0.049 | -0.022 to 0.023 |
| er_visit_14d | 158 / 21 / 36 | 0.886 (0.848 to 0.921) | logistic regression / logistic regression / stacked | 0.817 | 0.847 | 0.832 (0.776 to 0.885) | -0.016 to 0.055 | -0.044 to 0.011 |

Target `er_visit_30d` (ceiling 0.895)

| Candidate | Validation AUC, live / prior / all | Test AUC live (95% CI) | Test AUC prior (95% CI) | Test AUC all (95% CI) |
|---|---|---|---|---|
| logistic regression | 0.820 / 0.836 / 0.837 | 0.866 (0.822 to 0.897) | 0.885 (0.853 to 0.914) | 0.879 (0.845 to 0.909) |
| XGBoost | 0.804 / 0.825 / 0.811 | 0.846 (0.795 to 0.881) | 0.857 (0.819 to 0.885) | 0.854 (0.810 to 0.884) |
| LightGBM | 0.809 / 0.836 / 0.804 | 0.848 (0.793 to 0.887) | 0.861 (0.827 to 0.890) | 0.850 (0.808 to 0.880) |
| ensemble | 0.807 / 0.832 / 0.809 | 0.849 (0.797 to 0.886) | 0.861 (0.824 to 0.889) | 0.854 (0.810 to 0.883) |
| stacked | 0.820 / 0.838 / 0.835 | 0.866 (0.825 to 0.897) | 0.884 (0.852 to 0.912) | 0.879 (0.846 to 0.906) |
| selected, calibrated | logistic regression, isotonic / stacked, isotonic / logistic regression, isotonic | 0.856 (0.810 to 0.894) | 0.877 (0.844 to 0.904) | 0.870 (0.832 to 0.900) |

Target `care_need_90d` (ceiling 0.771)

| Candidate | Validation AUC, live / prior / all | Test AUC live (95% CI) | Test AUC prior (95% CI) | Test AUC all (95% CI) |
|---|---|---|---|---|
| logistic regression | 0.696 / 0.707 / 0.708 | 0.765 (0.741 to 0.789) | 0.772 (0.748 to 0.797) | 0.772 (0.748 to 0.797) |
| XGBoost | 0.693 / 0.711 / 0.714 | 0.748 (0.727 to 0.771) | 0.759 (0.734 to 0.783) | 0.758 (0.734 to 0.781) |
| LightGBM | 0.698 / 0.713 / 0.717 | 0.745 (0.723 to 0.769) | 0.758 (0.733 to 0.782) | 0.757 (0.731 to 0.781) |
| ensemble | 0.696 / 0.714 / 0.717 | 0.747 (0.726 to 0.771) | 0.760 (0.735 to 0.783) | 0.759 (0.733 to 0.782) |
| stacked | 0.701 / 0.716 / 0.716 | 0.758 (0.736 to 0.782) | 0.769 (0.746 to 0.793) | 0.770 (0.745 to 0.793) |
| selected, calibrated | stacked, sigmoid / stacked, isotonic / ensemble, sigmoid | 0.758 (0.736 to 0.782) | 0.767 (0.743 to 0.793) | 0.759 (0.733 to 0.782) |

Target `care_need_30d` (ceiling 0.750)

| Candidate | Validation AUC, live / prior / all | Test AUC live (95% CI) | Test AUC prior (95% CI) | Test AUC all (95% CI) |
|---|---|---|---|---|
| logistic regression | 0.716 / 0.727 / 0.722 | 0.732 (0.697 to 0.765) | 0.751 (0.715 to 0.782) | 0.747 (0.707 to 0.781) |
| XGBoost | 0.708 / 0.734 / 0.694 | 0.703 (0.659 to 0.744) | 0.733 (0.694 to 0.768) | 0.742 (0.702 to 0.781) |
| LightGBM | 0.709 / 0.733 / 0.703 | 0.693 (0.654 to 0.736) | 0.732 (0.693 to 0.776) | 0.721 (0.683 to 0.761) |
| ensemble | 0.710 / 0.736 / 0.701 | 0.700 (0.659 to 0.743) | 0.734 (0.695 to 0.773) | 0.734 (0.693 to 0.773) |
| stacked | 0.721 / 0.737 / 0.723 | 0.722 (0.685 to 0.760) | 0.752 (0.716 to 0.784) | 0.751 (0.712 to 0.786) |
| selected, calibrated | stacked, isotonic / stacked, sigmoid / stacked, sigmoid | 0.720 (0.683 to 0.754) | 0.752 (0.716 to 0.784) | 0.751 (0.712 to 0.786) |

Target `care_need_7d` (ceiling 0.796)

| Candidate | Validation AUC, live / prior / all | Test AUC live (95% CI) | Test AUC prior (95% CI) | Test AUC all (95% CI) |
|---|---|---|---|---|
| logistic regression | 0.710 / 0.724 / 0.686 | 0.747 (0.671 to 0.830) | 0.750 (0.675 to 0.829) | 0.762 (0.686 to 0.838) |
| XGBoost | 0.635 / 0.680 / 0.520 | 0.685 (0.593 to 0.784) | 0.691 (0.613 to 0.785) | 0.687 (0.602 to 0.793) |
| LightGBM | 0.620 / 0.655 / 0.521 | 0.695 (0.613 to 0.787) | 0.714 (0.642 to 0.797) | 0.707 (0.623 to 0.799) |
| ensemble | 0.630 / 0.671 / 0.517 | 0.696 (0.611 to 0.791) | 0.708 (0.634 to 0.796) | 0.704 (0.620 to 0.801) |
| stacked | 0.694 / 0.726 / 0.675 | 0.751 (0.672 to 0.836) | 0.750 (0.677 to 0.829) | 0.769 (0.701 to 0.842) |
| selected, calibrated | logistic regression, sigmoid / stacked, isotonic / logistic regression, sigmoid | 0.747 (0.671 to 0.830) | 0.747 (0.683 to 0.821) | 0.762 (0.686 to 0.838) |

Target `care_need_14d` (ceiling 0.749)

| Candidate | Validation AUC, live / prior / all | Test AUC live (95% CI) | Test AUC prior (95% CI) | Test AUC all (95% CI) |
|---|---|---|---|---|
| logistic regression | 0.721 / 0.736 / 0.708 | 0.722 (0.674 to 0.783) | 0.735 (0.688 to 0.790) | 0.729 (0.678 to 0.784) |
| XGBoost | 0.675 / 0.715 / 0.689 | 0.664 (0.602 to 0.729) | 0.698 (0.651 to 0.754) | 0.697 (0.645 to 0.758) |
| LightGBM | 0.683 / 0.710 / 0.686 | 0.672 (0.619 to 0.730) | 0.701 (0.653 to 0.758) | 0.697 (0.642 to 0.749) |
| ensemble | 0.681 / 0.715 / 0.690 | 0.671 (0.614 to 0.733) | 0.702 (0.656 to 0.756) | 0.700 (0.650 to 0.755) |
| stacked | 0.721 / 0.737 / 0.706 | 0.724 (0.675 to 0.786) | 0.736 (0.690 to 0.786) | 0.729 (0.678 to 0.784) |
| selected, calibrated | logistic regression, isotonic / stacked, sigmoid / logistic regression, sigmoid | 0.706 (0.662 to 0.771) | 0.736 (0.690 to 0.786) | 0.729 (0.678 to 0.784) |

Target `er_visit_7d` (ceiling 0.909)

| Candidate | Validation AUC, live / prior / all | Test AUC live (95% CI) | Test AUC prior (95% CI) | Test AUC all (95% CI) |
|---|---|---|---|---|
| logistic regression | 0.852 / 0.841 / 0.832 | 0.860 (0.784 to 0.923) | 0.870 (0.802 to 0.921) | 0.871 (0.799 to 0.923) |
| XGBoost | 0.687 / 0.818 / 0.720 | 0.805 (0.726 to 0.872) | 0.840 (0.776 to 0.892) | 0.822 (0.734 to 0.884) |
| LightGBM | 0.713 / 0.742 / 0.636 | 0.791 (0.713 to 0.861) | 0.807 (0.720 to 0.883) | 0.819 (0.706 to 0.912) |
| ensemble | 0.709 / 0.782 / 0.673 | 0.805 (0.726 to 0.875) | 0.828 (0.754 to 0.890) | 0.827 (0.729 to 0.903) |
| stacked | 0.839 / 0.847 / 0.825 | 0.859 (0.784 to 0.923) | 0.872 (0.804 to 0.923) | 0.876 (0.806 to 0.929) |
| selected, calibrated | logistic regression, skipped / stacked, skipped / logistic regression, skipped | 0.860 (0.784 to 0.923) | 0.872 (0.804 to 0.923) | 0.871 (0.799 to 0.923) |

Target `er_visit_14d` (ceiling 0.886)

| Candidate | Validation AUC, live / prior / all | Test AUC live (95% CI) | Test AUC prior (95% CI) | Test AUC all (95% CI) |
|---|---|---|---|---|
| logistic regression | 0.837 / 0.841 / 0.801 | 0.823 (0.760 to 0.872) | 0.847 (0.800 to 0.889) | 0.838 (0.784 to 0.889) |
| XGBoost | 0.736 / 0.796 / 0.760 | 0.756 (0.685 to 0.826) | 0.804 (0.745 to 0.849) | 0.791 (0.732 to 0.836) |
| LightGBM | 0.719 / 0.790 / 0.756 | 0.750 (0.668 to 0.827) | 0.793 (0.730 to 0.841) | 0.785 (0.725 to 0.835) |
| ensemble | 0.731 / 0.795 / 0.760 | 0.756 (0.679 to 0.827) | 0.801 (0.738 to 0.845) | 0.791 (0.733 to 0.838) |
| stacked | 0.815 / 0.835 / 0.801 | 0.814 (0.751 to 0.871) | 0.843 (0.797 to 0.885) | 0.832 (0.776 to 0.885) |
| selected, calibrated | logistic regression, isotonic / logistic regression, sigmoid / stacked, sigmoid | 0.817 (0.762 to 0.865) | 0.847 (0.800 to 0.889) | 0.832 (0.776 to 0.885) |

What this shows:

- The live inputs reproduce PR #126 exactly where the selected model is the same (care_need_7d 0.747, er_visit_7d
  0.860, er_visit_14d 0.817 and care_need_14d 0.706, all logistic regression).
- The history inputs (`prior`) help: the selected model's test ROC-AUC rises on six of seven targets and ties on
  care_need_7d (point estimates; for example care_need_30d 0.720 to 0.752, care_need_14d 0.706 to 0.736, er_visit_30d
  0.856 to 0.877).
- The trend inputs add nothing measurable on top. All minus prior, paired on the selected model, includes 0 for six
  targets and lies below 0 for care_need_90d (-0.018 to -0.001), where validation switched from the stacked model to
  the ensemble. Compared with the live inputs, `all` is better with the interval above 0 for care_need_30d (0.010 to
  0.051) and care_need_14d (0.001 to 0.044), which is the history inputs' doing. This fits the data: the planted rule
  reads age, diagnoses, smoking, SDOH, BMI and adherence, never vitals, labs, complaints or season, and the generator
  draws vitals, labs and complaints without a link to outcomes.
- Against the ceiling, the best selected model per target ranges from 0.002 above it (care_need_30d) to 0.039 below
  it: er_visit_30d 0.877 against 0.895, care_need_90d 0.767 against 0.771, care_need_30d 0.752 against 0.750 (at it), care_need_7d 0.762 against
  0.796, care_need_14d 0.736 against 0.749, er_visit_7d 0.872 against 0.909, er_visit_14d 0.847 against 0.886.
- NFR-4.1.1, which algorithm wins on validation: on the `all` inputs logistic regression wins four targets
  (er_visit_30d, care_need_7d, care_need_14d, er_visit_7d), the stacked model two (care_need_30d, er_visit_14d) and the
  tree ensemble one (care_need_90d). On the `prior` inputs the stacked model wins six of seven. XGBoost and LightGBM
  alone win none. On test the stacked model and logistic regression are within 0.01 of each other on every target
  and input set, and both are above every tree candidate on every target and input set.
- The 7-day targets have 18 and 9 calibration positives. `er_visit_7d` stays uncalibrated (under the 10 that
  calibration needs), so its scores rank patients but are not probabilities, and its intervals are 0.12 to 0.21
  wide.

## 3. What every candidate artifact stores (NFR-4.1.5, FR-3.1.3, NFR-4.1.4)

Command: `backend/scripts/retrain_candidates_experiment.py gate --model-dir DIR`; numbers in
[retrain-gate-2026-12-05.json](retrain-gate-2026-12-05.json). Same data, split and fitting as section 2 (the
`train` mode's selections are reproduced: the json's `selected_on_calibration` matches section 2's validation
winners for all 21 target and input-set pairs).

Each candidate is finished exactly the way live training finishes the model it picks: `finish_candidate` runs every
step `app.ml.train.train_target` runs after selection, on a copy of the fitted model (calibration on the calibration
slice, or the prior shift when it has too few positives; the F1 threshold there; one test report; the train-score
quantiles; the fairness table; the bias audit; SHAP importances). Its metrics have `train_target`'s shape, so a
bundle carries, per target:

- `bias_audit`: per-group rates and AUC by archetype, age band, gender, insurance type, race and ethnicity, the AUC
  gap review flags, and the PR #134 parity rates (selection rate and true positive rate gaps, groups with at least
  30 test positives);
- the Venn-Abers calibration slice on the model (`venn_abers`) and `test.calibrated_range` (its mean width on test);
- `test.cbpe_reference`, stored only when calibration lowered test ECE, as in training;
- for a stacked model, its weights (`stack`).

Bundles are written with `artifacts.save_bundle(..., make_current=False)`: versioned `models-candidate-2026-12-05-*.pkl`
files and their metrics, never `current.json` or `metrics.json`. The 14 bundles of this run (13 candidates and the
current model) were written to a scratch folder and are not committed. Checked after the run: all 14 load through
`artifacts.load_bundle` (sha256 verified), `app.main.metrics_view` shows a non-null `bias_audit` for all 7 targets of
each, 6 of 7 targets carry a Venn-Abers slice (`er_visit_7d` has 9 calibration positives, under the 10 calibration
needs, so it is not calibrated and gets no range, as in training), and no `current.json` was written.

Tests: `backend/tests/test_retrain_candidate_artifacts.py`. `finish_candidate` on the model live training picks
gives exactly `train_target`'s calibration, threshold, test metrics (calibrated range and CBPE reference included),
fairness table, bias audit and importances; the fitted model is left untouched; a stacked candidate carries every
field; and a candidate bundle loaded through the verified path fills `metrics_view`'s `bias_audit`, an "audited"
fairness note and an available calibrated range.

Per model, the seven targets in the order er_visit_30d / care_need_90d / care_need_30d / care_need_7d /
care_need_14d / er_visit_7d / er_visit_14d. Range width: the Venn-Abers mean width on test ("n/a": not calibrated).
CBPE bias: estimated minus realized on test ("not stored": calibration did not lower test ECE). Flags: summed over
the seven targets (bias review: a stable group pair's AUC gap above 0.05; parity: a selection or true positive rate
gap above 0.05).

| Model | Algorithm per target | Calibration | Range width (test mean) | CBPE bias ROC-AUC | CBPE bias F1 | Bias review flags | Parity flags |
|---|---|---|---|---|---|---|---|
| current model | logistic regression / LightGBM / logistic regression / logistic regression / logistic regression / logistic regression / logistic regression | isotonic / sigmoid / isotonic / sigmoid / isotonic / skipped / isotonic | 0.013 / 0.017 / 0.012 / 0.011 / 0.011 / n/a / 0.012 | -0.007 / -0.045 / +0.025 / -0.054 / not stored / not stored / not stored | +0.076 / +0.045 / +0.094 / -0.000 / not stored / not stored / not stored | 13 | 6 |
| all: logreg | logistic regression | isotonic / sigmoid / sigmoid / sigmoid / sigmoid / skipped / sigmoid | 0.012 / 0.017 / 0.014 / 0.009 / 0.012 / n/a / 0.011 | -0.018 / not stored / -0.052 / -0.097 / not stored / not stored / -0.076 | +0.033 / not stored / -0.010 / -0.023 / not stored / not stored / -0.080 | 16 | 9 |
| all: xgboost | XGBoost | sigmoid / sigmoid / sigmoid / sigmoid / sigmoid / skipped / sigmoid | 0.013 / 0.018 / 0.015 / 0.007 / 0.016 / n/a / 0.012 | -0.052 / -0.046 / -0.046 / -0.146 / -0.010 / not stored / -0.058 | +0.052 / +0.023 / +0.030 / -0.029 / +0.037 / not stored / -0.034 | 18 | 9 |
| all: lightgbm | LightGBM | sigmoid / sigmoid / sigmoid / sigmoid / sigmoid / skipped / sigmoid | 0.016 / 0.018 / 0.013 / 0.007 / 0.013 / n/a / 0.015 | -0.052 / -0.044 / -0.023 / -0.180 / -0.009 / not stored / -0.043 | +0.018 / +0.029 / +0.048 / +0.023 / +0.041 / not stored / +0.041 | 17 | 7 |
| all: ensemble | ensemble | sigmoid / sigmoid / sigmoid / sigmoid / sigmoid / skipped / sigmoid | 0.015 / 0.017 / 0.013 / 0.007 / 0.013 / n/a / 0.013 | -0.051 / -0.045 / -0.035 / -0.169 / -0.009 / not stored / -0.049 | +0.026 / +0.013 / +0.051 / -0.036 / +0.044 / not stored / +0.040 | 16 | 9 |
| all: stacked | stacked | isotonic / sigmoid / sigmoid / sigmoid / sigmoid / skipped / sigmoid | 0.012 / 0.018 / 0.014 / 0.008 / 0.012 / n/a / 0.011 | -0.009 / not stored / -0.047 / -0.113 / not stored / not stored / not stored | +0.058 / not stored / +0.014 / -0.048 / not stored / not stored / not stored | 16 | 7 |
| all: selected | logistic regression / ensemble / stacked / logistic regression / logistic regression / logistic regression / stacked | isotonic / sigmoid / sigmoid / sigmoid / sigmoid / skipped / sigmoid | 0.012 / 0.017 / 0.014 / 0.009 / 0.012 / n/a / 0.011 | -0.018 / -0.045 / -0.047 / -0.097 / not stored / not stored / not stored | +0.033 / +0.013 / +0.014 / -0.023 / not stored / not stored / not stored | 13 | 7 |
| prior: logreg | logistic regression | isotonic / sigmoid / isotonic / sigmoid / sigmoid / skipped / sigmoid | 0.012 / 0.019 / 0.014 / 0.009 / 0.011 / n/a / 0.012 | -0.015 / not stored / -0.005 / -0.063 / not stored / not stored / not stored | +0.053 / not stored / +0.035 / -0.031 / not stored / not stored / not stored | 16 | 8 |
| prior: xgboost | XGBoost | sigmoid / sigmoid / sigmoid / sigmoid / sigmoid / skipped / sigmoid | 0.014 / 0.018 / 0.015 / 0.009 / 0.013 / n/a / 0.011 | -0.043 / -0.052 / +0.001 / -0.034 / +0.011 / not stored / -0.028 | +0.048 / +0.030 / +0.052 / +0.015 / +0.043 / not stored / +0.058 | 18 | 6 |
| prior: lightgbm | LightGBM | sigmoid / sigmoid / sigmoid / sigmoid / sigmoid / skipped / isotonic | 0.014 / 0.018 / 0.013 / 0.009 / 0.010 / n/a / 0.011 | -0.029 / -0.050 / -0.005 / -0.065 / +0.002 / not stored / +0.060 | +0.061 / +0.027 / +0.044 / -0.010 / +0.027 / not stored / +0.126 | 17 | 8 |
| prior: ensemble | ensemble | sigmoid / sigmoid / sigmoid / isotonic / sigmoid / skipped / sigmoid | 0.013 / 0.016 / 0.013 / 0.009 / 0.010 / n/a / 0.010 | -0.035 / -0.051 / -0.002 / +0.005 / +0.008 / not stored / -0.021 | +0.057 / +0.033 / +0.049 / +0.025 / +0.048 / not stored / +0.063 | 19 | 8 |
| prior: stacked | stacked | isotonic / isotonic / sigmoid / isotonic / sigmoid / skipped / sigmoid | 0.013 / 0.015 / 0.014 / 0.009 / 0.011 / n/a / 0.011 | -0.021 / not stored / -0.035 / +0.011 / not stored / not stored / -0.051 | +0.045 / not stored / +0.011 / +0.033 / not stored / not stored / -0.073 | 16 | 9 |
| prior: selected | stacked / stacked / stacked / stacked / stacked / stacked / logistic regression | isotonic / isotonic / sigmoid / isotonic / sigmoid / skipped / sigmoid | 0.013 / 0.015 / 0.014 / 0.009 / 0.011 / n/a / 0.012 | -0.021 / not stored / -0.035 / +0.011 / not stored / not stored / not stored | +0.045 / not stored / +0.011 / +0.033 / not stored / not stored / not stored | 16 | 9 |
| live: stacked | stacked | isotonic / sigmoid / isotonic / sigmoid / sigmoid / skipped / isotonic | 0.013 / 0.019 / 0.012 / 0.011 / 0.012 / n/a / 0.012 | -0.007 / -0.056 / +0.027 / -0.065 / not stored / not stored / +0.056 | +0.084 / +0.038 / +0.091 / -0.019 / not stored / not stored / +0.041 | 14 | 7 |

Stacked weights (logistic regression / XGBoost / LightGBM log-odds) per target:

| Bundle | er_visit_30d | care_need_90d | care_need_30d | care_need_7d | care_need_14d | er_visit_7d | er_visit_14d |
|---|---|---|---|---|---|---|---|
| all: stacked | 0.66 / 0.30 / -0.02 | 0.51 / 0.50 / -0.02 | 0.69 / 0.15 / 0.10 | 0.83 / -0.11 / 0.12 | 0.79 / 0.19 / -0.13 | 0.74 / 0.05 / 0.04 | 0.73 / -0.21 / 0.35 |
| prior: stacked | 0.75 / 0.16 / 0.04 | 0.52 / 0.09 / 0.38 | 0.66 / 0.17 / 0.12 | 0.84 / 0.02 / 0.03 | 0.84 / 0.03 / 0.02 | 0.84 / 0.10 / -0.06 | 0.72 / -0.06 / 0.23 |
| live: stacked | 0.70 / 0.23 / 0.02 | 0.40 / 0.30 / 0.30 | 0.62 / -0.03 / 0.36 | 0.89 / -0.18 / 0.20 | 0.97 / -0.10 / 0.04 | 0.80 / 0.12 / -0.03 | 0.73 / 0.04 / 0.14 |

What this shows:

- Once a candidate is promoted, its bundle fills what the 2026-12-04 sweep found empty on staging: `bias_audit`
  (NFR-4.1.5; null for all three live targets today), the calibrated range (FR-3.1.3; "trained before calibrated
  ranges were stored" today) and the CBPE reference (NFR-4.1.4), on every target that calibrates.
- The calibrated range is narrow everywhere it exists: a mean width of 0.007 to 0.019 on 1,000 calibration patients.
- The CBPE reference is stored on 3 to 6 of the 7 targets per model; isotonic and sigmoid calibration often did not
  lower test ECE on the small 7 and 14-day targets.
- The stacked model leans on logistic regression on every target (weight 0.40 to 0.97); the tree weights are small
  and sometimes negative, because XGBoost's and LightGBM's log-odds are close to each other, so the meta-learner
  splits or offsets them.
- Every model, the current one included, raises bias review flags (13 to 19 summed over seven targets) and parity
  flags (6 to 9): at these group sizes AUC gaps above 0.05 are common. This is the audit doing its job, not a
  verdict on any one candidate.
