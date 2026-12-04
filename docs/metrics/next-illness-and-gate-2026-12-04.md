# Next illness top 3 and the gate rule with a group minimum (2026-12-04)

> Demo on synthetic data. Not clinically validated.

Candidate work only. The live model, its targets, thresholds, model selection and the promotion gate's default are
unchanged: `python -m app.ml.train` still trains `app.ml.train.TARGETS` on `FEATURE_COLS`, no live model file was
written, and the default `/predict` output is unchanged (`NEXT_CONDITIONS_ENABLED` is off by default).

Local setup, the same as [horizons-and-gate-2026-12-03.md](horizons-and-gate-2026-12-03.md) (PR #126): a copy of
that run's local Postgres 16 data (10,000 patients from `generate_fallback(10000)` with the generator's clock pinned
to 2026-08-21, then `rearrange_outcomes` unchanged, seed 20261127; and its copy on which the simulated clinic ran to
2026-12-02), the live time split 70/10/20 (7,000 / 1,000 / 2,000 patients by `patient_time`). Every interval is a
95% patient bootstrap (200 rounds) over the test slice. The generator, the planted rule, the labels of the existing
targets and the splits are unchanged.

## 1. FR-3.1.5 next illness, top 3

Command: `backend/scripts/next_conditions_experiment.py`; numbers in
[next-illness-2026-12-04.json](next-illness-2026-12-04.json). Code: `backend/app/ml/next_conditions.py`.

What is predicted. For each of 10 condition groups, whether the patient gets a first diagnosis of that group in the
12 months after the index date; a group the patient already had before the index date is never "new". The index
date for this target is `as_of` minus 365 days (2025-08-21), so the whole label window, 2025-08-21 to 2026-08-21,
lies inside the data (the live index date, 2026-05-23, has only 90 days of data after it). Top 3 = the three
highest-scoring groups the patient does not already have. Top-3 hit rate = among the test patients with at least
one new group (315 of 2,000), the share for whom at least one of the three is one of them.

Groups. The generator stores a placeholder `icd10_code` on every diagnosis row (one of 50 random codes, all
starting with E, whatever the condition), so the codes cannot be grouped. The groups come from the condition name,
mapped to its ICD-10 category:

| Group | ICD-10 | New in train / calibration / test |
|---|---|---|
| high blood pressure | I10 | 472 / 57 / 137 |
| type 2 diabetes | E11 | 150 / 25 / 34 |
| osteoarthritis | M15-M19 | 109 / 13 / 33 |
| asthma | J45 | 96 / 21 / 30 |
| depression | F32-F33 | 86 / 15 / 24 |
| COPD | J44 | 72 / 13 / 32 |
| anxiety | F41 | 82 / 5 / 19 |
| chronic kidney disease | N18 | 37 / 5 / 12 |
| heart failure | I50 | 32 / 3 / 5 |
| atrial fibrillation | I48 | 24 / 2 / 9 |

Inputs (`INPUT_COLS`), all from before the index date: age, sex, BMI, smoker, number of social risk factors, one
flag per group already held (diagnoses with onset before the index date; a missing onset counts as before) and
their count. Encounter types are left out on purpose: `rearrange_outcomes` placed the acute visit types on every
past encounter using diagnoses dated before the live index date (2026-05-23), which for this earlier index includes
diagnoses inside this label window, so a prior ER or acute visit count would carry the label backwards.

Leakage test (`backend/tests/test_next_conditions.py`): adding diagnoses on and after the index date leaves the
inputs identical, and the same check fails for a builder that reads diagnoses up to the end of the label window
(the test asserts it fails). A Postgres test checks that the serving query reads only diagnoses before its index
date.

Candidates: the frequency baseline (each group's training rate of new onset among patients without it), logistic
regression and LightGBM, one model per group, fitted on the training slice. Selection: the best top-3 hit rate on
the calibration (validation) slice; the test slice was read once, after.

| Candidate | Calibration top-3 hit rate (95% CI) | Test top-3 hit rate (95% CI) |
|---|---|---|
| frequency baseline | 0.676 (0.583 to 0.748) | 0.667 (0.613 to 0.721) |
| logistic regression (selected) | 0.682 (0.583 to 0.755) | 0.664 (0.606 to 0.724) |
| LightGBM | 0.636 (0.556 to 0.715) | 0.619 (0.565 to 0.679) |
| fixed top 3 (high blood pressure, type 2 diabetes, osteoarthritis for everyone) | | 0.635 (0.584 to 0.683) |
| ceiling: the generator's own ranking | | 0.667 (0.613 to 0.721) |

Per-group test ROC-AUC, groups with at least 30 test positives, among the patients who did not already have the
group (the frequency baseline gives every such patient the same score, so its AUC is 0.5):

| Group (test positives) | Logistic regression (selected) | LightGBM |
|---|---|---|
| high blood pressure (137) | 0.506 (0.457 to 0.563) | 0.502 (0.448 to 0.557) |
| type 2 diabetes (34) | 0.438 (0.355 to 0.525) | 0.555 (0.470 to 0.645) |
| osteoarthritis (33) | 0.540 (0.429 to 0.638) | 0.535 (0.413 to 0.642) |
| COPD (32) | 0.495 (0.374 to 0.603) | 0.495 (0.387 to 0.594) |
| asthma (30) | 0.469 (0.385 to 0.560) | 0.438 (0.353 to 0.528) |

Depression (24), anxiety (19), chronic kidney disease (12), atrial fibrillation (9) and heart failure (5) have fewer
than 30 test positives, so no AUC is reported for them.

The planted-signal ceiling. The generator plants no next-diagnosis structure. `generate_fallback` (phase 7) draws
each condition once per patient, independently of every other condition and attribute, with a fixed prevalence,
and an onset date uniform over 30 to 1,825 days before its clock; `rearrange_outcomes` moves encounter types only.
So whether a patient gets a given group in the window does not depend on anything the model can see, except that a
group already held cannot be new. The best possible ranking is therefore the prevalence order among the groups the
patient does not already have, the same for every patient with the same held groups, and every per-group ROC-AUC is
0.5 in expectation. That ranking scores 0.667 (0.613 to 0.721) on test. The frequency baseline learned almost the
same order from the training rates; it differs only in putting anxiety before COPD (82 against 72 new cases in
training), which the generator ties at 0.06. On these test patients both rankings score 0.667.

What this shows:

- The selected model, 0.664 (0.606 to 0.724), is at the ceiling and the frequency baseline, and below the NFR-4.1.2
  target of 0.70. The ceiling itself is below 0.70, so no model can reach the target on this data: the result is
  the honest one, a baseline-level score, and every per-group interval includes 0.5.
- Skipping the groups a patient already has is worth about 0.03 over the brief's fixed top 3 (0.667 against 0.635).
- Logistic regression won selection by one calibration patient's worth (0.682 against 0.676, 151 patients), which
  is noise; on test it is 0.003 below the baseline. LightGBM fits noise and is lower on both slices.
- The SHAP evidence the model gives on this data is therefore noise too ("already has COPD" raising depression,
  for example): it shows what moved the score, and here nothing real moves it.

Serving, as candidate code only. With `NEXT_CONDITIONS_ENABLED=true`, `/predict` and the patient record add
`next_conditions`: `available`, `index_date` (the latest encounter in the data; inputs strictly before it),
`window_days` 365, `algorithm`, `groups` (up to 3: `group`, `icd10`, `name`, `score`, and `evidence`, the up
to 3 inputs that raised that group's score most, in plain words, with their SHAP value in log-odds; the group's own
"already has" flag is left out, since it is always 0 for a group that can be new) and a `note` that the scores rank
groups and are not calibrated (hence `score`, not `probability`). The model is read from `next-conditions.pkl` in
`MODEL_DIR` only when the file's sha256 equals `NEXT_CONDITIONS_SHA256` (empty by default, so never), checked
before anything is unpickled; the `.sha256` file the experiment's `--model-dir` writes next to it is for the operator
to copy and is not trusted. Without a loaded model the block is `available: false` with the reason "the
next-conditions model is not installed"; only a loaded model is cached, so a file installed later is picked up on
the next request. The field is in no visibility field group, so only the full clinical view (physician, nurse) gets
it: for every other role, the de-identified admin included, the block is not computed at all. The risk card shows a
"Possible new conditions in the next 12 months" section when the field is present and nothing otherwise. With the
setting off (the default), neither response has the field.

## 2. The gate rules re-run with the group minimum

Command: `backend/scripts/gate_minimum_experiment.py --inputs missed` and `--inputs history`; numbers in
[gate-min-2026-12-04.json](gate-min-2026-12-04.json) and [gate-min-history-2026-12-04.json](gate-min-history-2026-12-04.json).
The PR #126 candidates were retrained the same way as `horizons_gate_experiment.py gate` (same fit, the same
validation-only selection and calibration, the same current model per target), and each saved result now carries
the test positives of every bias-audit group (`stored.<target>.group_positives`), so the 30-positive minimum can be
applied exactly. Every rule runs through the real `app.ml.retrain.promotion_gate` on the test slice, with the same
AUC check (no target's test ROC-AUC below the current model's):

- today's rule, `pair` (the default, unchanged);
- the soft rule, `max_gap_interval` as PR #126 had it: blocks only when the paired 95% interval of a dimension's
  largest-gap widening lies wholly above 0.01 (run with point cap 1.0, which no AUC gap widening can exceed, and
  minimum 1, so every stable group is judged);
- the soft rule with the 0.03 point cap (`PROMOTION_BIAS_POINT_CAP` default, PR #130);
- the soft rule with the cap and the 30-positive minimum (`PROMOTION_BIAS_MIN_POSITIVES` default, PR #130).

The history-input candidates reproduce PR #126's test ROC-AUCs to four places. The missed-appointment LightGBM and
ensemble candidates differ by up to 0.002 on ER (LightGBM 0.8272 against 0.8251), the run-to-run LightGBM difference
PR #126 describes; no decision below depends on it.

PR #118's history inputs (current model: logistic regression for ER and care_need_30d, LightGBM for care_need_90d):

| Candidate | AUC check | Today's rule | Soft | Soft + cap | Soft + cap + minimum |
|---|---|---|---|---|---|
| after logreg | passes | blocks (19 pairs) | promotes | promotes | promotes |
| after xgboost | blocks (ER ties at 0.8559 and is below unrounded) | blocks (14 pairs) | bias passes, AUC blocks | AUC blocks; cap: care_need_30d age band, by 0.106 | AUC blocks; cap: care_need_30d age band, by 0.120 |
| after lightgbm | passes | blocks (14 pairs) | promotes | blocks: care_need_30d age band, by 0.099 | blocks: care_need_30d age band, by 0.086 |
| after ensemble | passes | blocks (15 pairs) | promotes | blocks: care_need_30d age band, by 0.104 | blocks: care_need_30d age band, by 0.104 |
| after selected | passes | blocks (14 pairs) | promotes | blocks: care_need_30d age band, by 0.104 | blocks: care_need_30d age band, by 0.104 |

Step 2's candidates (missed appointments, current model: logistic regression, XGBoost, logistic regression): every
rule promotes none of the five, because the AUC check blocks all five (care_need_30d and ER test ROC-AUC 0.0004 to
0.039 below the current model's). Their bias checks: today's rule blocks all five (4 to 10 pairs); the soft rule,
with or without the cap and the minimum, passes all five (largest point widening 0.024, under the cap).

Which rule promotes what, and why:

- Today's rule promotes none of the ten: its pair check trips on every candidate, as in PR #126.
- The soft rule promotes four (history logreg, LightGBM, ensemble, selected): no interval lies wholly above 0.01.
- The cap brings that to one, the history logistic regression (better on every target: 0.885 against 0.856,
  0.772 against 0.745, 0.751 against 0.716; largest widening 0.028, or 0.023 with the minimum). The other three widen the care_need_30d
  age-band gap by 0.099 to 0.104.
- The 30-positive minimum changes nothing here. It leaves out the care_need_30d age bands under 45 (22 positives)
  and 45 to 64 (27), which PR #126 could not check. The two bands left, 65 to 79 and 80 and over, still widen by
  0.086 to 0.120 (the current model's gap between them is 0.014; the candidates' 0.099 to 0.134). So the blocks were
  not an artifact of small groups. For ER the minimum leaves out every group except women (24 male positives), so
  no ER dimension is judged at all under it; for care_need_90d only the excellent-adherence archetype (29).
- The live gate default stays `pair`; nothing here changes it.


## 3. What the Venn-Abers range and CBPE need, stored at training time

Live training (`train_target`) already keeps the calibration slice's raw scores and outcomes on every calibrated
model (`RiskModel.venn_abers`, PR #131). It now also stores the CBPE reference in the test metrics,
`test.cbpe_reference` (`app.ml.drift.cbpe_reference`): the label-free estimate (F1 at the model's threshold and
ROC-AUC) on the test slice's own calibrated scores, the realized test F1 and ROC-AUC, and the bias (estimated minus
realized). It is stored only when calibration was applied and lowered test ECE, the same scores `cbpe_check` trusts;
otherwise it is null. Reporting only: `cbpe_check`, `/ops/drift`, the model, its calibration, threshold and
selection are unchanged (`backend/tests/test_training_stores_cbpe_reference.py`). A later live estimate can then be
compared with the stored estimate rather than the realized value, so its own bias cancels; that comparison is not
built.

The gate candidates above get the same: per candidate and target, `stored.<target>.calibrated_copy` holds the
calibration method, the Venn-Abers mean width on test and, only when calibration lowered test ECE (as in training),
the CBPE reference. The gate scores each candidate as
fitted (uncalibrated unless it is the selected model, as in PR #126), so these come from a copy calibrated on the
calibration slice the way live training does (isotonic or sigmoid by cross-validated Brier); the current model and
the selected candidates were already calibrated. With `--model-dir`, each set is also written as versioned bundles
(`models-candidate-*.pkl`, never `current.json`) whose models carry `venn_abers`, and whose metrics carry the CBPE
reference; the bundles were written to a scratch folder and are not committed. The bias audit's parity gaps
(selection rate and true positive rate, PR #134) are in `stored.<target>.parity_gaps`.

PR #118's history inputs: calibrated range mean width (Venn-Abers, test) and CBPE bias (estimated minus realized on test, ROC-AUC / F1), ER / care_need_90d / care_need_30d. "not stored": calibration did not lower test ECE, so, as in training, no CBPE reference.

| Model | Range width | CBPE bias, ROC-AUC | CBPE bias, F1 |
|---|---|---|---|
| current model | 0.013 / 0.017 / 0.012 | -0.007 / -0.045 / +0.025 | +0.076 / +0.045 / +0.094 |
| after logreg | 0.012 / 0.019 / 0.014 | -0.015 / not stored / -0.005 | +0.053 / not stored / +0.035 |
| after xgboost | 0.013 / 0.016 / 0.015 | -0.042 / -0.055 / -0.005 | +0.032 / +0.042 / +0.042 |
| after lightgbm | 0.014 / 0.018 / 0.013 | -0.029 / -0.050 / -0.005 | +0.061 / +0.027 / +0.044 |
| after ensemble | 0.013 / 0.017 / 0.014 | -0.035 / -0.053 / -0.005 | +0.051 / +0.025 / +0.046 |
| after selected | 0.014 / 0.018 / 0.014 | -0.029 / -0.050 / -0.005 | +0.061 / +0.027 / +0.046 |

PR #118's history inputs: largest parity gaps at the calibration-slice F1 threshold (groups with at least 30 test positives), selection rate / true positive rate

| Model | ER | care_need_90d | care_need_30d | Parity flags (above 0.05) |
|---|---|---|---|---|
| current model | none judged / none judged | 0.742 (age band) / 0.499 (age band) | 0.221 (age band) / 0.307 (age band) | 6 |
| after logreg | none judged / none judged | 0.724 (age band) / 0.577 (age band) | 0.174 (age band) / 0.225 (age band) | 8 |
| after xgboost | none judged / none judged | 0.734 (age band) / 0.460 (age band) | 0.207 (age band) / 0.065 (age band) | 7 |
| after lightgbm | none judged / none judged | 0.747 (age band) / 0.548 (age band) | 0.242 (age band) / 0.151 (age band) | 8 |
| after ensemble | none judged / none judged | 0.739 (age band) / 0.573 (age band) | 0.246 (age band) / 0.079 (insurance) | 6 |
| after selected | none judged / none judged | 0.747 (age band) / 0.548 (age band) | 0.246 (age band) / 0.079 (insurance) | 7 |

Step 2's candidates (missed appointments): calibrated range mean width (Venn-Abers, test) and CBPE bias (estimated minus realized on test, ROC-AUC / F1), ER / care_need_90d / care_need_30d. "not stored": calibration did not lower test ECE, so, as in training, no CBPE reference.

| Model | Range width | CBPE bias, ROC-AUC | CBPE bias, F1 |
|---|---|---|---|
| current model | 0.014 / 0.015 / 0.012 | -0.018 / +0.039 / +0.000 | +0.029 / +0.063 / +0.031 |
| after logreg | 0.014 / 0.015 / 0.013 | -0.017 / +0.056 / +0.001 | +0.033 / +0.126 / +0.033 |
| after xgboost | 0.014 / 0.015 / 0.015 | +0.049 / +0.036 / +0.021 | +0.073 / +0.061 / +0.051 |
| after lightgbm | 0.013 / 0.015 / 0.010 | +0.032 / +0.063 / +0.007 | +0.084 / +0.090 / +0.036 |
| after ensemble | 0.013 / 0.019 / 0.013 | +0.003 / +0.036 / +0.014 | +0.055 / +0.060 / +0.029 |
| after selected | 0.014 / 0.015 / 0.013 | -0.017 / +0.036 / +0.001 | +0.033 / +0.061 / +0.033 |

Step 2's candidates (missed appointments): largest parity gaps at the calibration-slice F1 threshold (groups with at least 30 test positives), selection rate / true positive rate

| Model | ER | care_need_90d | care_need_30d | Parity flags (above 0.05) |
|---|---|---|---|---|
| current model | 0.003 (sex) / 0.205 (sex) | 0.775 (age band) / 0.677 (age band) | 0.513 (age band) / 0.400 (age band) | 10 |
| after logreg | 0.001 (sex) / 0.176 (sex) | 0.744 (age band) / 0.750 (age band) | 0.509 (age band) / 0.368 (age band) | 10 |
| after xgboost | 0.006 (sex) / 0.081 (sex) | 0.777 (age band) / 0.725 (age band) | 0.469 (age band) / 0.330 (age band) | 9 |
| after lightgbm | 0.003 (sex) / 0.062 (sex) | 0.762 (age band) / 0.742 (age band) | 0.520 (age band) / 0.456 (age band) | 11 |
| after ensemble | 0.007 (sex) / 0.048 (sex) | 0.780 (age band) / 0.776 (age band) | 0.501 (age band) / 0.365 (age band) | 9 |
| after selected | 0.001 (sex) / 0.176 (sex) | 0.777 (age band) / 0.725 (age band) | 0.509 (age band) / 0.368 (age band) | 10 |

What this shows:

- The calibrated range is narrow on every candidate: a mean width of 0.010 to 0.019 on 1,000 calibration patients.
  It reflects only how uncertain the calibration itself is; it is not a confidence interval.
- The CBPE bias is not a constant. On the ROC-AUC estimate it runs from -0.055 (history XGBoost, care_need_90d)
  to +0.063 (missed-appointments LightGBM, care_need_90d); the F1 estimate reads high on every model and target,
  by 0.025 to 0.126. PR #132 saw the estimate read high by about 0.02 on the in-memory cohort. Here the size, and
  for ROC-AUC the sign, depend on the model and target, so a single correction would not do: comparing a live estimate with the one stored for that
  model, as above, is the fix this data supports. Isotonic calibration's ties (PR #126: 12 to 25 distinct scores on
  some targets) feed both the estimate and the realized value, which is one reason the two differ.
- Parity: ER has no dimension with two groups of at least 30 test positives in the history set, so no ER parity gap
  is judged there; in the missed set only sex is. The age-band gaps are large for every model, current one included
  (selection rate 0.17 to 0.78 between the highest and lowest band judged), because the planted rule raises the
  risk by 0.04 log-odds per year of age above 45: the older bands have far more outcomes, and at one threshold far
  more of them are flagged. A selection-rate gap here mostly reflects different base rates, not a model defect;
  the true-positive-rate gaps (equal opportunity) are the more telling ones, and they too are mostly largest by
  age band. Candidates move them both ways: history care_need_30d, current model 0.307, logistic regression 0.225,
  XGBoost 0.065. The audit stays reporting only; no gate reads it.

## Not done

- No next-illness model is live: the serving code is off by default, no `next-conditions.pkl` is in any deployed
  model directory, and the frontend section renders only when the API sends the field.
- The live CBPE check still compares with the realized test values; reading `cbpe_reference` instead is not built.
- No horizon, input, rule or threshold went live, and the gate default stays `pair`.
- LightGBM and XGBoost ran with the existing libomp from the local Anaconda install
  (`DYLD_FALLBACK_LIBRARY_PATH`), as in PR #126; nothing was installed.
