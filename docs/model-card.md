# Model card: PredictiveCare risk models

> Demo on synthetic data. Not clinically validated. Do not use for care decisions.
> SHAP attributions describe what moved the model's score, not what causes the outcome.

## What the models predict

| Target | Label |
|---|---|
| `er_visit_30d` | an ER visit in the 30 days after the index date |
| `care_need_30d` | an ER, inpatient or urgent-care encounter in the 30 days after the index date |
| `care_need_90d` | the same, over 90 days |

Candidate targets, trained as candidates in PR #142 and not served while `TRAIN_HORIZON_TARGETS` is off, its
default (FR-3.1.1 and FR-3.1.3, [ml/horizons.py](../backend/app/ml/horizons.py); see "Training settings" below):
`care_need_7d`, `care_need_14d` (ER, inpatient or urgent care in [index, index+7d) and [index, index+14d)),
`er_visit_7d` and `er_visit_14d` (ER only). Same definitions as the live labels over shorter windows, the same 17
features from before the index date (all 33 servable inputs with `TRAIN_SERVING_INPUTS`), and the same training code per target (`train.train_target`):
`python -m app.ml.horizons --source postgres --out DIR` trains them and writes only `DIR/horizons-postgres.json`
(never a model file, `current.json` or `metrics.json`). `load_postgres` puts the index date 90 days before the data's
end, so both windows have closed. On the in-memory test cohort (20,000 patients; each positive 30-day label gets a
first-event day drawn uniformly in [0, 30)) the rates are 5.05% (`care_need_7d`), 9.73% (`care_need_14d`), 5.49%
(`er_visit_7d`) and 11.22% (`er_visit_14d`), against 20.57% and 23.72% for the 30-day labels. That cohort draws
`er_visit_30d` and `care_need_30d` independently, so there an ER label is not a subset of the care-need one; the
Postgres labels nest as their definitions do.

## Status: live, candidate, not built (acceptance re-run of 2026-12-04, staging)

The re-run checked staging at main 2a3c115 (PR #136). "Tests only" means the repo's tests prove it but it was not
seen working on staging.

- Live: the three targets above, one model each on the 17 features in `train.FEATURE_COLS` (staging
  `20261129T024855Z-a230e92`: er_visit_30d LightGBM 0.652, care_need_30d logistic regression 0.656, care_need_90d
  logistic regression 0.659 test ROC-AUC). The re-run marked NFR-4.1.2 (quality targets 0.78 and 0.75) FAIL,
  NFR-4.1.1 (tree models primary) PARTIAL because trees win on 1 of 3 targets, NFR-4.1.5 (bias audit) PARTIAL because
  the live metrics have no `bias_audit` yet, and NFR-4.1.4 (drift, with the CBPE estimate) PASS on tests only.
- NFR-4.1.2 next-illness part (top-3 hit rate 0.70): not reachable on synthetic data (generator plants no
  next-diagnosis pattern; ceiling 0.667, [next-illness-2026-12-04.json](metrics/next-illness-2026-12-04.json));
  judged on real data only. No structure is planted to reach it (owner, 2026-12-04).
- Live on staging with that model: the top 5 factors with a percent share per prediction (FR-3.4.4, PASS) and the
  outcome rate of held-out patients with similar scores, with its 95% interval (FR-3.1.3). The calibrated range and
  the CBPE reference are empty for it, because it was trained before they were stored; the next retrain fills them.
- Around the model, not changes to it: nightly batch scoring stores each patient's scores with the model version
  (NFR-4.4.2, tests only at the re-run; a first staging run afterwards scored 10,000 patients in 9.6 s); the CDS Hooks service shows the same scores and top 5 factors
  (NFR-4.5.3, PASS); the FHIR R4 read API serves patient data, not scores (NFR-4.5.1, PASS); HL7 v2 ADT ingestion
  feeds encounters, off on staging (NFR-4.5.2, tests only);
  fairness rates by group and the risk card note (#134; on staging the note reads "Not audited for this model
  version"); clinician reliance logging (#135). Merged after the re-run, tests only: the caregiver portal (#137), which
  shows a caregiver reminders, adherence rates and approved visits and no risk score, and the simulated wearables
  feed (#138), which is not a model input; its trust-score device signal sits behind `TRUST_DEVICE_SIGNAL`, off.
- Candidates, not served with today's settings: the 7-day and 14-day labels above (live training and serving
  behind `TRAIN_HORIZON_TARGETS`, off), the fixed-average tree ensemble, the stacked meta-learner (#142; a live
  candidate behind `TRAIN_STACKED_CANDIDATE`, off), and the next-illness
  top 3 model (FR-3.1.5, PARTIAL; served only with `NEXT_CONDITIONS_ENABLED=true` and its pinned sha256; test top-3
  hit rate 0.664, the frequency baseline 0.667). The gate's bias check defaults to `pair` in the code;
  since 2026-12-05 staging and production set the softer rule (`PROMOTION_BIAS_RULE=max_gap_interval`, point cap
  0.03 and minimum 30 test positives at their defaults, with the one-group fallback of #143), so their retrains are
  judged by it. A candidate reaches serving only through a retrain that passes the promotion gate,
  and then only with one of the training settings below turned on.
- Candidate inputs, servable but read by no live model: the history inputs `prior_er_12m`, `prior_acute_12m`,
  `severity_index`, the appointment input `missed_appts_90d` and the FR-3.1.2 trend inputs (`TREND_FEATURE_COLS`,
  #142). Serving computes them (see Data) whenever a served model reads one; the live model reads none of them.
  `TRAIN_SERVING_INPUTS` (off) trains every model on all 33.
- Not built: an outcome component in the trust score (FR-3.2.3). A quarterly bias-audit schedule (NFR-4.1.5) was added after the re-run (#141, tests only).

Intended use: a portfolio demo of a time-honest training pipeline, calibration, explanations and a clinician gate. Not intended for any real patient.

## Data

- Demo model in the results below: version `20261128T015035Z-nogit` (live until the retrain of 2026-11-30; see the note under Results for the versions live now), trained on 10,000 synthetic patients copied from a local synthetic 100K cohort, sampled only from patients that have visits. History length is blended: 5,000 patients with 2 years of events, 3,000 with 5 years, 2,000 with 1 year. Visit types were rearranged by the planted-risk rule below (`rearrange_outcomes.py`). Source Postgres, `as_of` 2026-08-21, index date 2026-05-23. These facts are recorded in the run's metrics file on the Railway models volume, which is not committed to the repo.
- Source: Postgres seeded with `python -m app.data.ingest_synthea --fallback` (synthetic patients, no real person). The fallback run ends with `app.data.rearrange_outcomes`, which plants the outcome signal described below; on an existing database it can be run on its own.
- Index date = latest encounter in the database minus 90 days (`as_of` and `index_date` are in metrics.json). Every feature uses events strictly before the index date; labels use only the window after it.
- 17 features: age, sex, BMI, smoker, SDOH risk count, insurance type (one-hot), diagnosis and active-medication counts, adherence rate over the last 90 days and a year earlier, adherence trend, response latency, average systolic BP and heart rate. Archetype labels and prior ER counts are excluded as leaky (the script asserts this).
- Serving computes the same features with the same defaults in `get_patient_features`. A model bundle that names an
  input the serving row does not provide is flagged with a logged error when it is loaded and refused at every score
  (patient page, list, batch, drift, alerts), never scored as if that input were 0 (`app.main.unservable_inputs`).
- Serving can compute all 33 inputs (`train.SERVING_INPUT_COLS`): the 17 above plus the 16 candidate inputs
  (`train.CANDIDATE_INPUT_COLS`), with training's own queries and builders, only from rows dated before the scoring
  date. It adds the 16 only when a served model reads one, so the live model's serving is unchanged (its scores are
  bit-for-bit the same on a local check). Parity with training and the leakage check are tested on Postgres
  (`tests/test_servable_inputs_pg.py`); there is no SQLite serving path.

## Planted outcome signal (documented, synthetic)

The generator draws every encounter type at random from a fixed list (office visits about half the time, no inpatient
type), independent of the patient, so on its own the labels carry no signal. `app.data.rearrange_outcomes` creates no data: it keeps every encounter row, its patient, date and
chief complaint, and the overall count of each encounter type. It only changes which rows hold an acute type
(inpatient, er, urgent_care), so that acute visits concentrate in patients with a higher planted risk:

| Input (all from before the index date) | Weight on the logit scale |
|---|---|
| Age | 0.04 per year above 45 |
| Diagnoses with onset before the index date | heart failure 1.0, COPD 0.9, CKD 0.8, type 2 diabetes 0.6, atrial fibrillation 0.4, asthma 0.3, hypertension 0.25, depression 0.2, anxiety 0.15, osteoarthritis 0.1, any other 0.2 |
| Smoker | 0.6 |
| SDOH risk factors | 0.35 each |
| BMI below 18.5 or 35 and above | 0.5 |
| Poor adherence: 1 minus the adherence rate in the 90 days before the index date | x 2.0 |
| Erratic adherence: absolute change from the same 90 days a year earlier | x 2.0 |

Adherence rates come from the adherence events with the same windows as training, not from the archetype label,
which is not a model input. Each encounter row gets the key 1.5 x risk + Gumbel noise (seeded, drawn in
encounter_id order); the rows with the highest keys take the acute types, as many as there were. A second, independent
seeded key (1.5 x risk + fresh Gumbel noise) then gives the most serious types to the riskiest of those rows. This is a weighted draw without replacement with weight exp(1.5 x risk).
Dates are not changed, so the index date and the time split are the same before and after. A second run changes
nothing. On the earlier 1,000-patient run (measured once; the numbers are not stored in the repo) the riskiest fifth of
patients had 83% of their encounters acute, the lowest fifth 5%. The test checks only that the share rises by
quintile and that the top quintile has more than 4 times the bottom one.

The direction of every weight is clinically plausible; the sizes are chosen to make the signal recoverable at
demo scale, not taken from any study. The model does not see the kind of diagnosis (only the count), so part of
the planted risk is noise to it. The numbers below therefore show that the pipeline recovers a known, planted
signal, not that it would work on real patients.

Ceiling: the planted risk itself, scored on the test patients with no training, shows how well the planted rule
ranks the outcome. It is not a strict upper bound, because the label also depends on how many visits each patient
has. The ceiling and the FR-3.1.4 candidate inputs (prior ER and acute visits, a Charlson-style severity index; not
in the live model) are reported in [metrics/fr-3-1-4-features.md](metrics/fr-3-1-4-features.md). Missed
appointments in the 90 days before the index date (`missed_appts_90d`, from the simulated clinic's
`appointment_history`) is a candidate input too, trained as a candidate in #126 and #142 and not in the live model. The FR-3.1.2 trend
inputs (`TREND_FEATURE_COLS`) and a stacked meta-learner are candidates as well, not in the live model; their numbers,
against the same ceiling, are in [metrics/retrain-candidates-2026-12-05.md](metrics/retrain-candidates-2026-12-05.md).

## Training (one script: `python -m app.ml.train`)

1. Cohort split by enrolment date (the test set is the most recently enrolled patients over the same label window): patients sorted by enrolment date (first recorded encounter), cut 70/10/20 into train, calibration and test. No patient is in two slices.
2. Fit four candidates on train: a logistic regression baseline (standardised, unweighted), XGBoost and LightGBM (both class-weighted with `scale_pos_weight`), and the ensemble that averages the two tree models' log-odds.
3. On the calibration slice only: pick the candidate with the best ROC-AUC, choose isotonic or sigmoid calibration by 5-fold CV Brier, and pick the decision threshold that maximises F1. Calibration is skipped, and says why, when the slice has fewer than 10 positives or 10 negatives.
4. Report once on the untouched test slice: ROC-AUC, PR-AUC, Brier, precision, recall and F1 at the chosen threshold, reliability bins and ECE before and after calibration. Calibrated metrics are only claimed when test ECE did not get worse.
5. Save `models-<version>.pkl`, its `.sha256`, `metrics.json` and a `current.json` manifest. The API refuses a file whose hash does not match.

### Training settings (all off)

- `TRAIN_HORIZON_TARGETS`: also trains the four 7 and 14-day targets above through steps 1 to 5 and the promotion
  gate. `/predict`, the risk card and the nightly batch scores show them; alerts, drift, the bias audit, follow-up
  suggestions, overrides, ratings and the patient lists keep the three live targets.
- `TRAIN_SERVING_INPUTS`: every model trains on the 33 servable inputs (`train.SERVING_INPUT_COLS`, Postgres only);
  the gate scores the current model on its own inputs.
- `TRAIN_STACKED_CANDIDATE`: step 2 adds the stacked meta-learner as a fifth candidate (left out when the training
  slice has fewer than 2 positives or 2 negatives); step 3 is unchanged.

With all three unset, training and serving are byte-identical to main before them
(`backend/tests/test_training_settings_off.py`). One deliberate difference: a current model that reads candidate
inputs (only possible after `TRAIN_SERVING_INPUTS` was on) is now scored on them by the gate, where main stopped the
retrain with an error.

## Results: demo model `20261128T015035Z-nogit` (10,000 synthetic patients)

Newer models are live now: on 2026-12-02 `GET /health` reported `20261130T203047Z-nogit` on production (from the retrain workflow run of 2026-11-30 20:30 UTC; its metrics file is not copied here yet) and `20261129T024855Z-a230e92` on staging, whose `/models/metrics` gave test ROC-AUC 0.652 (er_visit_30d, LightGBM), 0.656 (care_need_30d, logistic regression) and 0.659 (care_need_90d, logistic regression). `/health` and `/models/metrics` are the source for the live version and its numbers.

Version `20261128T015035Z-nogit`, read from `metrics-20261128T015035Z-nogit.json` on the Railway models volume (not committed; the table below is copied from that file and cannot be reproduced from the repo). Source Postgres, `as_of` 2026-08-21, index date 2026-05-23; every feature uses events strictly before the index date. Serving and the drift check anchor features the same way as each other. The calibration slice chose the model, the calibration and the decision threshold (max F1); the test slice was read once. F1 is at that threshold, not at 0.5.

| Target | Selected | Calibrated | Test ROC-AUC | F1 | Threshold | Brier |
|---|---|---|---|---|---|---|
| er_visit_30d | LightGBM | yes | 0.657 | 0.212 | 0.061 | 0.082 |
| care_need_90d | logistic regression | yes | 0.659 | 0.453 | 0.178 | 0.208 |
| care_need_30d | LightGBM | yes | 0.624 | 0.261 | 0.067 | 0.112 |

How to read this: in that run every target beats chance, so the pipeline recovers the planted signal on a larger and more mixed cohort than before. All three targets are calibrated, so the app shows a percent; an uncalibrated target would show a rank, not a percent.

### History: 1,000-patient run

The earlier 1,000-patient database (version `20261127T205414Z-e025414`, [metrics/postgres-1000-planted.json](metrics/postgres-1000-planted.json)) gave test ROC-AUC 0.829 / 0.681 / 0.640 for er_visit_30d / care_need_90d / care_need_30d, with only 9 to 32 test positives per target and calibration skipped for two targets. Before the outcome rearrangement the same database scored at chance (0.417 / 0.555 / 0.408, [metrics/postgres-1000-before.json](metrics/postgres-1000-before.json)). An earlier 600-patient run without the planted signal is kept in [metrics/postgres-demo-600.json](metrics/postgres-demo-600.json).

## Sanity check: the pipeline recovers a known signal

Command: `python -m app.ml.train --source memory --n 20000 --label "demo: in-memory synthetic sanity check"`. Full output: [metrics/memory-sanity-20k.json](metrics/memory-sanity-20k.json). The in-memory cohort draws outcomes from a logistic function of the features, so a working pipeline must beat chance.

| Target | Selected | Test ROC-AUC | PR-AUC | Brier (before -> after calibration) | ECE (before -> after) | F1 at chosen threshold |
|---|---|---|---|---|---|---|
| er_visit_30d | logreg + sigmoid | 0.689 | 0.436 | 0.220 -> 0.169 | 0.222 -> 0.014 | 0.455 |
| care_need_90d | logreg + sigmoid | 0.691 | 0.626 | 0.222 -> 0.218 | 0.066 -> 0.021 | 0.629 |
| care_need_30d | logreg + sigmoid | 0.695 | 0.378 | 0.220 -> 0.147 | 0.266 -> 0.017 | 0.426 |

The logistic baseline wins here because the simulated outcome is itself logistic; XGBoost and LightGBM land 0.004 to 0.012 ROC-AUC below it (see the json). This is a check of the code, not evidence about real patients.

## Real-data benchmark

The live demo model above is trained on synthetic data only and is not changed by this section. A separate
benchmark runs the same training machinery on a public de-identified dataset; full report, column mapping and
sources in [benchmark/uci-diabetes.md](benchmark/uci-diabetes.md), numbers in
[benchmark/uci-diabetes.json](benchmark/uci-diabetes.json).

- Data: UCI dataset 296, "Diabetes 130-US Hospitals for Years 1999-2008" (Clore, Cios, DeShazo and Strack, 2014,
  [doi:10.24432/C5230J](https://doi.org/10.24432/C5230J)), CC BY 4.0. Archive sha256
  `f82ac129da2ddd2299391ff6fbae3a6a58b3edcf59ac9d7bd480c00fe453112a`, 3,170,254 bytes; fetched by
  `backend/scripts/uci_diabetes.py fetch`, never committed.
- Cohort: 99,340 of 101,766 encounters (2,423 discharged to hospice or as expired and 3 with unknown gender
  removed), 69,987 patients. Label: readmitted within 30 days of discharge (`<30`), positive rate 11.4%.
- Two feature tracks, both on the same split and the same test patients:
  - pipeline-compatible: 26 model features from 14 dataset columns, mapped to the closest live-pipeline features
    (age band midpoint, sex, race, admission type, diagnosis and medication counts, prior-year outpatient,
    emergency and inpatient visits, lab procedures, A1C result, insulin and diabetes-medication changes), with the
    live pipeline's fixed hyperparameters. BMI, smoking, SDOH, insurance, adherence and vitals have no usable
    equivalent and are left out.
  - full-feature: those 26 plus 37 more (63 in all): discharge disposition and admission source in fixed groups,
    length of stay, primary and secondary diagnoses in the ICD-9 groups of
    [Strack et al., 2014](https://doi.org/10.1155/2014/781670), the patient's earlier encounters in the file
    (count, how many were readmitted within 30 days, days in hospital), number of changed medications and the
    max glucose result. Hyperparameters chosen by 5-fold patient-grouped cross-validation inside the training
    slice only.
- Split: unique patients shuffled with seed 42 and cut 70/10/20, so no patient is in two slices (the file has no
  dates, so the live time-ordered split cannot be used). Model choice, calibration and the max-F1 threshold come
  from the calibration slice; the test slice is read once per track.

| Selected model (test slice, 19,886 encounters, 2,199 positives) | ROC-AUC (95% CI) | PR-AUC (95% CI) | F1 at chosen threshold | Brier | ECE |
|---|---|---|---|---|---|
| Pipeline-compatible: ensemble + sigmoid calibration | 0.641 (0.626 to 0.656) | 0.199 (0.181 to 0.221) | 0.256 (threshold 0.130) | 0.095 | 0.005 |
| Full-feature: ensemble + isotonic calibration | 0.673 (0.661 to 0.687) | 0.215 (0.197 to 0.232) | 0.276 (threshold 0.143) | 0.094 | 0.008 |

Intervals come from 200 bootstrap resamples of test patients. Paired on the same resampled patients, the
full-feature track is ahead by 0.032 ROC-AUC (95% CI 0.023 to 0.040) and 0.016 PR-AUC (0.007 to 0.023). Tuning
moved cross-validated ROC-AUC by 0.003 at most over the live settings, so the gain is mostly the added features;
the largest by mean absolute SHAP are prior-year inpatient visits, discharge home or not, and days in hospital on
earlier encounters. Always predicting the base rate scores Brier 0.098. On the first encounter per patient
(69,987 rows, positive rate 9.0%) ROC-AUC is 0.604 and 0.648. Published predictive work on this dataset reports
AUC of about 0.58 to 0.67 for 30-day readmission
([Shang et al., 2021](https://doi.org/10.1186/s12911-021-01423-y);
[Emi-Johnson and Nkrumah, 2025](https://doi.org/10.7759/cureus.82437)), with splits not described as
patient-level; the full-feature track's candidates (0.657 to 0.676) reach just past the top of that range.

Leakage: test ROC-AUC above 0.70 was set in advance as the point to stop and investigate; neither track reached
it. The report's leakage section lists the checks: no patient in two slices or two tuning folds, tuning on exactly
the training rows, history features built only from encounters with a lower `encounter_id` (tested by brute-force
rebuild and by changing later encounters), evidence in the data that `encounter_id` rises with time, and no
single feature above 0.61 ROC-AUC alone on the training slice.

Limits: this shows the pipeline on real de-identified data; it does not show clinical value. The records are from
1999 to 2008, there is one random patient split and no external or prospective validation, discrimination is
modest, race is a model input because it was requested (contested in clinical models; rates by race and sex for
both tracks are in the report), the history features assume `encounter_id` follows time (supported by the data,
not stated by it), and neither track uses every column.

## Fairness by adherence archetype (test slice)

Each run reports, per archetype, the observed and mean predicted rate, the share flagged at the chosen threshold, recall, false positive rate and ROC-AUC (`targets.<target>.fairness` in the json; shown on the admin page). A group needs 5 positives and 5 negatives before its rates are compared. On the 1,000-patient run only care_need_90d had enough cases per group, and its gaps were within noise.

The planted rule makes poor adherence a risk factor, so the poor-adherence group is flagged more often by design. Archetype is not a model input (it is excluded as leaky) and the planted rule does not read it; it is only the grouping.

## Bias audit by demographic group (test slice)

Each run also reports the same rates and ROC-AUC by age band (under 45, 45 to 64, 65 to 79, 80 and over), gender (from `gender_m`: M, or not M for female or not recorded) and insurance type (`targets.<target>.bias_audit`). Every pair of groups in one dimension whose AUC differs by more than 0.05 is flagged for a bias review; a group needs 20 positives and 20 negatives for a stable AUC and is marked, not compared, otherwise. It is computed after the model, calibration and threshold are chosen and nothing reads it back, so it changes none of them. Race and ethnicity (`patients.race`, `patients.ethnicity`; a missing value is "not recorded") are audit groups too, from the Postgres training frame: they are not model inputs and not in the groups the retrain promotion gate compares, so the gate is unchanged. The in-memory test cohort has no such columns, and the audit then says so (`race_ethnicity`). When any pair is above 0.05 the audit sets `review_needed` and lists each pair in words in `review_flags` (for example "race: black vs white AUC gap 0.0712 is above 0.05, review needed"); that is a flag for a bias remediation review, not a block on promotion. A race or ethnicity group under 11 patients is reported by name only, marked "fewer than 11", with no counts or rates.

Status of the live model (20261129T024855Z-a230e92): its `bias_audit` is null for all three targets because it was trained before this report existed, so no pair is flagged or cleared yet; the numbers come with the next training run. A quarterly schedule (`.github/workflows/bias-audit.yml`, `GET /ops/bias-audit`) runs the same audit on live labelled outcomes the model never saw and opens a `bias-review` issue when an AUC gap is above 0.05; it changes no model.

## Lifecycle

- Deploy: automatic after the CI workflow (lint, test, test-rx, test-postgres, test-frontend, narrative-eval) passes on a push to `main`; also by hand, and then too only for a commit whose own CI run on `main` succeeded.
- Drift: nightly check, PSI and a two-sample KS test (read at the baseline's decile edges) on every feature and every target's score, against a baseline built from the same population the live check scores, plus an AUC-drop check: live ROC-AUC on outcomes after the model's data end against its test ROC-AUC, flagged when the drop is above 0.03 and a bootstrap 95% interval of the difference lies below 0, and "not enough labels" with the count until 200 labelled patients (50 positives, 50 negatives) exist. Any flag opens the drift issue; only PSI drift starts a retrain. Results go to the Monitor workflow's job summary.
- Label-free estimate (NFR-4.1.4): the drift report also carries `cbpe`, an estimated F1 at the live threshold and an estimated ROC-AUC per target from the live calibrated scores (confidence-based performance estimation, [arXiv:2505.05295](https://arxiv.org/abs/2505.05295)), marked `possible_quality_drop` when either is more than 0.03 below the test value, or below the estimate stored at training on the model's own test slice (`cbpe_reference`) when the loaded model has one, which cancels the method's own bias (the live model predates the stored reference, so it is still compared with its test values). It needs no outcomes, so it can speak before the AUC check, but it is blind to concept drift and depends on the scores staying calibrated; on the in-memory sanity cohort it read about 0.02 above the real test ROC-AUC on the test slice itself, so without a stored reference a real drop of about 0.05 is needed before it flags. It opens no issue and starts no retrain; the AUC check on real outcomes stays the final word.
- Simulated clinic (`app/sim`, [ops/clinic-sim.md](ops/clinic-sim.md)): after the data's end the synthetic patients move forward one day at a time, add-only and seeded, with outcomes drawn from the planted rule above (re-scored daily, plus a weight for new social risk factors), never from the model's scores, and a documented drift. Live AUC on those outcomes is a check that the pipeline notices change; it says nothing about real patients.
- Retrain: weekly, and also when the drift check reports `drift`.
- Clinician overrides: evaluation feedback only below 200. From 200 on, the latest override per patient and target is a soft training label at weight 0.5 where no observed outcome exists yet (an observed outcome in the closed label window always wins), on the train slice only and never for held-out patients. Every retrain (with or without overrides) replaces the current model only if it passes the gate on held-out outcomes: ROC-AUC per target higher where override labels were used and not lower elsewhere, and no bias-audit group pair's AUC gap wider by more than 0.01 (`app/ml/feedback.py`, `app/ml/retrain.py`). That bias check is the code default, `pair`; staging and production run the softer `max_gap_interval` rule since 2026-12-05 (README, Retraining). The live model was trained before this rule and on no overrides.

## Explanations

- Each prediction returns its top 8 features by absolute SHAP value. Trees use exact TreeSHAP (the libraries' native contribution output, checked against `shap.TreeExplainer` in the tests); the baseline uses linear SHAP with the training mean as background; the ensemble averages its members.
- FR-3.4.4: each prediction also returns `explanation` (`backend/app/ml/explain.py`): the top 5 factors with a plain label, the direction and `contribution_pct`, each factor's share of the summed absolute SHAP of those 5 (whole percents that add up to 100), plus `top5_share_of_all_pct`, the part of the absolute SHAP over all 17 features those 5 carry. The clinician patient page shows this table. The de-identified admin view drops it, as it drops `top_features`. The template narrative (`_fallback_narrative` in `backend/app/services/narratives.py`) names the same 5 factors with the same shares, largest first; eight features use wording the narrative checks accept (`NARRATIVE_LABELS` in `backend/app/ml/explain.py`). Each factor carries that wording as `narrative_label`, and the clinician risk card and the CDS Hooks card show it, so both cards and the narrative use the same words (`label` keeps the plain label). An uncalibrated score's template names the factors without shares.
- FR-3.1.3 similar patients: each calibrated prediction returns `interval` (`backend/app/ml/intervals.py`): among held-out test patients in the same score bin of the model's stored reliability table (`targets.<target>.test.reliability`, ten equal-width bins cut exactly as training cuts them), the observed outcome rate k/n and its Wilson 95% interval, shown on the risk card as "Patients with similar scores: 31% had the outcome (95%: 25-38%, n=180)". It is an interval for that group's outcome rate, not for the patient's own risk, and every patient in a bin gets the same one. A bin with fewer than 30 patients is joined with its two adjacent bins only; if that is still fewer than 30, the card says "too few similar patients" rather than pooling scores further away. It reads the stored table only: the live model, its calibration, thresholds and selection are unchanged. An uncalibrated score gets none, and a model whose metrics lack the table says so. Only the three live horizons have one; 7-day and 14-day predictions are served only with `TRAIN_HORIZON_TARGETS` (off), and then get one the same way.
- FR-3.1.3 and FR-3.3.1 calibrated range: each calibrated prediction also returns `calibrated_range`
  (`backend/app/ml/venn_abers.py`), by inductive Venn-Abers ([Vovk and Petej, UAI 2014](https://arxiv.org/abs/1211.0025);
  inductive form in [Vovk, Petej and Fedorova, NeurIPS 2015](https://arxiv.org/abs/1511.00213)). Training keeps the
  calibration slice's uncalibrated scores and outcomes on the model (`RiskModel.venn_abers`); for a new score, isotonic
  regression is fitted on them plus that score with outcome 0 and with outcome 1, and `p0` and `p1` are the two fits
  read at the score (`p0` is never above `p1`). Under exchangeability of the calibration slice and the patient, one of
  the two is a calibrated probability, the one for the outcome that happens; the gap is how unsure the calibration is
  at that score. It is a calibrated range, not a confidence interval: it says nothing about drift or about errors the
  calibration slice cannot show. The risk card shows "Calibrated range: 15.3 to 22.2%" with a note that it comes from the calibration data. The shown risk percent comes
  from the model's own isotonic or sigmoid calibrator, so it can sit outside the range. Training reports the mean
  width on the test slice (`targets.<target>.test.calibrated_range.mean_width`, read on at most 1,000 test patients
  evenly spaced in the slice, so a large retrain stays quick). On the in-memory sanity cohort
  (`--source memory --n 20000`, 2,000 calibration and 4,000 test patients, sigmoid calibration on every target) the
  mean width is 0.010 (er_visit_30d), 0.013 (care_need_90d) and 0.010 (care_need_30d), and the shown percent lies
  inside the range for 27%, 13% and 10% of test patients (on the 1,000-patient sample the widths are 0.0098, 0.0132
  and 0.0101). The card says so next to the range. On 1,500 in-memory patients (150 calibration) the mean
  width is 0.057 to 0.062. The live model, its calibration, threshold and selection are unchanged. A model pickled
  before this (the live one) has no stored slice, so `p0` and `p1` are null with the reason "this model was trained
  before calibrated ranges were stored; the next retrain adds them"; an uncalibrated score gets none either.
- SHAP explains the uncalibrated log-odds. Calibration is a monotone map applied afterwards, so it does not flip the direction of any feature.
- An LLM narrative is shown only if every feature it names is in that patient's top SHAP features, in the same direction and size order; otherwise the template is shown (see the README).

## Limits

- Synthetic data only; no external or prospective validation; not clinically validated.
- The feature-outcome link is planted by the documented rule above; recovering it checks the code, not clinical validity.
- 10,000 synthetic patients with a planted signal; test ROC-AUC 0.62 to 0.66 in the live run (Railway volume file), and no external validation.
- Fairness is reported by archetype, age band, gender, insurance type, race and ethnicity (all but archetype from the next training run on); an AUC gap above 0.05 is flagged for review, not acted on automatically.
- Attribution is not causation: a feature with a large SHAP value is not a treatment target.
- Scores from a target without calibration should not be read as calibrated risks; the app shows them as a rank, not a percent.
