# FR-3.1.4 inputs: ceiling, before and after (2026-12-02)

> Demo on synthetic data plus one public benchmark. Not clinically validated.

This is a candidate change only. The live model, its thresholds and its model selection are unchanged:
`python -m app.ml.train` still trains on the 17 features in `app.ml.train.FEATURE_COLS`, serving and drift read the
same 17, and no model file was written by this experiment. Command: `backend/scripts/fr314_experiment.py`
(modes `synthetic`, `memory`, `uci`). Numbers below are copied from the json files next to this page.

## What was added

FR-3.1.4 asks the ER model for adherence, missed appointments in the last 90 days, a chronic-condition severity
index, social determinants, insurance and historical ER use. Adherence, the SDOH count and insurance were already
inputs. Added, as candidates (`app.ml.train.HISTORY_FEATURE_COLS`), all from rows dated before the index date:

| Feature | Definition |
|---|---|
| `prior_er_12m` | ER encounters in the 365 days before the index date |
| `prior_acute_12m` | ER, inpatient and urgent-care encounters in the same window (the care_need label's types) |
| `severity_index` | Charlson-style weight sum over diagnoses with onset before the index date, divided by 5: congestive heart failure 1, chronic pulmonary disease 1 (COPD or asthma, once), renal disease 2 (every CKD row read as moderate or severe), diabetes without end-organ damage 1 ([Charlson et al., 1987](https://doi.org/10.1016/0021-9681(87)90171-8)). The generator's other conditions are not in the index and weigh 0. Range 0.0 to 1.0. |

Missed appointments in the last 90 days: skipped in the run below. The appointment history comes from branch
`live/clinic-sim`, which was not on GitHub during this run, and by its design it writes appointments only for
simulated days after the data's end, so no patient has an appointment row before this cohort's index date
(2026-05-23) and the feature would be 0 for everyone.

Added since (2026-12-03), as a candidate, not trained yet: `missed_appts_90d` (`app.ml.train.APPOINTMENT_FEATURE_COLS`,
`appointment_features` and `load_appointments`), the booked visits with status `missed` in `appointment_history`
dated in the 90 days before the index date (index - 90 days included, the index date itself excluded). A database
without the table (the simulated clinic never ran) gives 0 for every patient. It is not in `FEATURE_COLS`, so
training, serving and drift are unchanged. `fr314_experiment.py synthetic` now also reports it per target under
`missed_appointments` (live set before, live set plus `missed_appts_90d` after, and its single-feature AUC). What it
can show depends on the data: `load_postgres` puts the index date 90 days before the latest encounter, and the
simulator writes appointments only for simulated days, so the 90-day window is covered only where it overlaps
simulated days (about 12 of 90 days after a catch-up from 2026-08-22 to 2026-12-02; the whole window once the clinic
has run 180 days). Leakage: `backend/tests/test_missed_appointments.py` adds missed and attended visits on and after
the index date and requires an identical result, a builder that reads into the label window fails that check, and
Postgres tests check the loading query.

Leakage: `backend/tests/test_fr314_features.py` rebuilds the features after adding ER, inpatient and urgent-care
visits and new diagnoses on and after the index date and requires an identical result; a builder that counts ER
visits through index + 30 days fails that same check (the test asserts it fails). A Postgres test checks that the
loading queries read only rows before the index date. The old `er_visits_1y` stays in `LEAKY_FEATURES`; the new
names are different columns computed from encounters before the index date only.

## Synthetic data (planted signal)

Local run, numbers in [fr-3-1-4-synthetic.json](fr-3-1-4-synthetic.json). Database: a new local Postgres 16
seeded by `app.data.ingest_synthea.generate_fallback(10000)` (the `--fallback` path) with the generator's clock
pinned to 2026-08-21 (the deployed data end), then `app.data.rearrange_outcomes` unchanged (88,173 of 175,158 encounters
moved, seed 20261127, from the seed log, not committed). `as_of` 2026-08-21, index date 2026-05-23, the live time split 70/10/20 (7,000 / 1,000 /
2,000 patients). This is not the staging or production cohort: those 10,000 patients were sampled from a 100K
cohort with blended history lengths (1, 2 or 5 years), while every local patient has the generator's full 5 years.
Local scores are therefore much higher than the deployed 0.62 to 0.66 and are comparable only with each other.

Ceiling: the planted rule's own risk (`rearrange_outcomes.planted_risk`, from the same pre-index inputs the rule
read), scored on the test patients with no training. It is the best ranking the rule allows. It is not a strict
upper bound: whether a patient has an acute visit in the label window also depends on how many visits the
generator gave them, which prior visit counts partly reveal.

| Target | Test positives | Ceiling ROC-AUC (95% CI) | Selected before | Selected after | Best candidate after |
|---|---|---|---|---|---|
| er_visit_30d | 58 | 0.895 (0.863 to 0.920) | 0.856 (0.810 to 0.894) | 0.861 (0.827 to 0.890) | logistic regression 0.885 (0.853 to 0.914) |
| care_need_90d | 352 | 0.771 (0.745 to 0.796) | 0.745 (0.723 to 0.769) | 0.758 (0.733 to 0.782) | logistic regression 0.772 (0.748 to 0.797) |
| care_need_30d | 124 | 0.750 (0.712 to 0.784) | 0.716 (0.677 to 0.753) | 0.733 (0.694 to 0.771) | logistic regression 0.751 (0.715 to 0.782) |

"Best candidate after" is read off the test slice for this report only; it was not the selection rule.

Target `er_visit_30d`

Ceiling (planted risk itself): 0.895 (0.863 to 0.920)

Test positives: 58; calibration positives: 44

| Candidate | Calibration AUC before | Test AUC before (95% CI) | Calibration AUC after | Test AUC after (95% CI) | After minus before (95% CI) |
|---|---|---|---|---|---|
| logistic regression | 0.820 | 0.866 (0.822 to 0.897) | 0.836 | 0.885 (0.853 to 0.914) | 0.004 to 0.035 |
| XGBoost | 0.804 | 0.846 (0.795 to 0.881) | 0.826 | 0.856 (0.817 to 0.888) | -0.014 to 0.031 |
| LightGBM | 0.809 | 0.848 (0.793 to 0.887) | 0.836 | 0.861 (0.827 to 0.890) | -0.013 to 0.036 |
| ensemble | 0.807 | 0.849 (0.797 to 0.886) | 0.833 | 0.860 (0.825 to 0.889) | -0.011 to 0.032 |
| selected, calibrated | logistic regression, isotonic | 0.856 (0.810 to 0.894) | LightGBM, sigmoid | 0.861 (0.827 to 0.890) | -0.023 to 0.029 |


Target `care_need_90d`

Ceiling (planted risk itself): 0.771 (0.745 to 0.796)

Test positives: 352; calibration positives: 235

| Candidate | Calibration AUC before | Test AUC before (95% CI) | Calibration AUC after | Test AUC after (95% CI) | After minus before (95% CI) |
|---|---|---|---|---|---|
| logistic regression | 0.696 | 0.765 (0.741 to 0.789) | 0.707 | 0.772 (0.748 to 0.797) | -0.003 to 0.014 |
| XGBoost | 0.693 | 0.748 (0.727 to 0.771) | 0.708 | 0.761 (0.738 to 0.784) | 0.003 to 0.023 |
| LightGBM | 0.698 | 0.745 (0.723 to 0.769) | 0.713 | 0.758 (0.733 to 0.782) | 0.002 to 0.022 |
| ensemble | 0.696 | 0.747 (0.726 to 0.771) | 0.712 | 0.761 (0.737 to 0.784) | 0.004 to 0.022 |
| selected, calibrated | LightGBM, sigmoid | 0.745 (0.723 to 0.769) | LightGBM, sigmoid | 0.758 (0.733 to 0.782) | 0.002 to 0.022 |


Target `care_need_30d`

Ceiling (planted risk itself): 0.750 (0.712 to 0.784)

Test positives: 124; calibration positives: 89

| Candidate | Calibration AUC before | Test AUC before (95% CI) | Calibration AUC after | Test AUC after (95% CI) | After minus before (95% CI) |
|---|---|---|---|---|---|
| logistic regression | 0.716 | 0.732 (0.697 to 0.765) | 0.727 | 0.751 (0.715 to 0.782) | 0.004 to 0.032 |
| XGBoost | 0.708 | 0.703 (0.659 to 0.744) | 0.734 | 0.730 (0.689 to 0.763) | 0.008 to 0.046 |
| LightGBM | 0.709 | 0.693 (0.654 to 0.736) | 0.733 | 0.732 (0.693 to 0.776) | 0.020 to 0.060 |
| ensemble | 0.710 | 0.700 (0.659 to 0.743) | 0.736 | 0.733 (0.694 to 0.771) | 0.015 to 0.053 |
| selected, calibrated | logistic regression, isotonic | 0.716 (0.677 to 0.753) | ensemble, sigmoid | 0.733 (0.694 to 0.771) | -0.010 to 0.042 |

Every interval is a 95% bootstrap over test patients (200 rounds); "after minus before" is paired on the same
resampled patients. Selection and calibration come from the calibration (validation) slice only, with the live
rule (best calibration-slice ROC-AUC); this experiment sets no threshold. Test scores of all four candidates are
reported, but none of them feeds back into selection or calibration.

What this shows:

- Every target beats chance with the whole interval above 0.5, before and after (NFR-4.1.2 synthetic clause).
- With the new inputs every candidate moves toward the ceiling. The logistic baseline gets closest: 0.885 of 0.895
  (er_visit_30d), 0.772 of 0.771 (care_need_90d, at the ceiling within noise), 0.751 of 0.750 (care_need_30d).
- Gains that hold on the paired interval: the logistic baseline on er_visit_30d (0.004 to 0.035) and care_need_30d
  (0.004 to 0.032); the tree models and the ensemble on care_need_90d and care_need_30d; the selected model on
  care_need_90d (0.002 to 0.022). For the selected model on er_visit_30d and care_need_30d the interval includes 0,
  because the calibration slice switched candidates (see the next section).
- Training-slice ROC-AUC of each new input alone: prior_er_12m 0.797, prior_acute_12m 0.790, severity_index 0.608
  (er_visit_30d). Prior visits are strong here because the planted rule placed pre-index acute visits with the same
  risk it used for the label window: on this data they are a second noisy draw of the planted risk, so their value
  may be overstated compared with real patients. They are still honest inputs (before the index date, tested).


## In-memory sanity cohort (20,000 patients)

`load_memory` draws each outcome from a logistic function of the features plus noise. Its noise-free part, scored on
the test slice, is the ceiling ([fr-3-1-4-memory.json](fr-3-1-4-memory.json)); the published sanity run
([memory-sanity-20k.json](memory-sanity-20k.json)) is within 0.006 of it on every target, so there is nothing left
for new features to find there (the cohort has no encounters or diagnoses to build them from).

| Target | Ceiling ROC-AUC (95% CI) | Published selected model (logistic regression) |
|---|---|---|
| er_visit_30d | 0.690 (0.673 to 0.708) | 0.689 |
| care_need_90d | 0.696 (0.681 to 0.715) | 0.691 |
| care_need_30d | 0.700 (0.678 to 0.718) | 0.695 |

## UCI benchmark (real de-identified data)

Same patient-level split as [benchmark/uci-diabetes.md](../benchmark/uci-diabetes.md) (seed 42, 19,886 test
encounters, 13,997 test patients, 2,199 positives), numbers in
[benchmark/fr-3-1-4-uci.json](../benchmark/fr-3-1-4-uci.json). Prior-year inpatient, emergency and outpatient counts
were already inputs of both published tracks. The one new input that exists in this data is the severity index:
`charlson_index`, the Charlson weight sum over the three recorded diagnoses in the ICD-9-CM coding of
[Deyo, Cherkin and Ciol, 1992](https://doi.org/10.1016/0895-4356(92)90133-8). The full track keeps the published
tuned hyperparameters (chosen on the training slice before this change). The "before" rows reproduce the published
results (0.641 and 0.673).

Pipeline-compatible track (26 features, then 27; live pipeline settings):

Test positives: 2199; calibration positives: 1112

| Candidate | Calibration AUC before | Test AUC before (95% CI) | Calibration AUC after | Test AUC after (95% CI) | After minus before (95% CI) |
|---|---|---|---|---|---|
| logistic regression | 0.640 | 0.635 (0.623 to 0.649) | 0.644 | 0.638 (0.624 to 0.652) | -0.001 to 0.007 |
| XGBoost | 0.647 | 0.641 (0.626 to 0.655) | 0.649 | 0.644 (0.630 to 0.657) | -0.001 to 0.007 |
| LightGBM | 0.646 | 0.641 (0.626 to 0.655) | 0.649 | 0.644 (0.630 to 0.657) | -0.002 to 0.007 |
| ensemble | 0.647 | 0.641 (0.626 to 0.656) | 0.649 | 0.644 (0.630 to 0.658) | -0.001 to 0.007 |
| selected, calibrated | ensemble, sigmoid | 0.641 (0.626 to 0.656) | LightGBM, sigmoid | 0.644 (0.630 to 0.657) | -0.002 to 0.006 |

Full-feature track (63 features, then 64; published tuned settings):

Test positives: 2199; calibration positives: 1112

| Candidate | Calibration AUC before | Test AUC before (95% CI) | Calibration AUC after | Test AUC after (95% CI) | After minus before (95% CI) |
|---|---|---|---|---|---|
| logistic regression | 0.661 | 0.657 (0.644 to 0.671) | 0.664 | 0.658 (0.645 to 0.671) | -0.001 to 0.002 |
| XGBoost | 0.684 | 0.675 (0.662 to 0.688) | 0.683 | 0.676 (0.663 to 0.690) | -0.001 to 0.003 |
| LightGBM | 0.683 | 0.675 (0.663 to 0.689) | 0.684 | 0.675 (0.662 to 0.689) | -0.002 to 0.002 |
| ensemble | 0.684 | 0.676 (0.663 to 0.689) | 0.684 | 0.676 (0.663 to 0.690) | -0.001 to 0.002 |
| selected, calibrated | ensemble, isotonic | 0.673 (0.661 to 0.687) | ensemble, sigmoid | 0.676 (0.663 to 0.690) | 0.001 to 0.005 |

How to read this: "After minus before" is a paired 95% bootstrap interval over the same resampled test patients
(200 rounds). Against NFR-4.1.2:

- Pipeline-compatible track: 0.644 (0.630 to 0.657) after, 0.641 (0.626 to 0.656) before. The whole interval is
  above 0.62 both times; the 0.67 stretch is not reached. The severity index adds 0.002 to 0.003 per candidate,
  and every paired interval includes zero, so the gain is not shown.
- Full-feature track: 0.676 (0.663 to 0.690) after, 0.673 (0.661 to 0.687) before. Above 0.62 with the whole
  interval; the point estimate is above the 0.67 stretch both before and after, but the lower end of the interval
  (0.663) is not, so the stretch is met on the point estimate only. Every candidate's paired interval includes
  zero: the severity index adds nothing measurable here. The selected model's 0.003 (0.001 to 0.005) comes from
  calibration, not from the new input: after the change the calibration slice chose sigmoid instead of isotonic,
  and isotonic had cost the published model 0.002 of ranking (raw ensemble 0.676, isotonic 0.673; see the next
  section).
- The code reads the file's ICD-9 values as written: leading zeros restored (42 is 042) and trailing zeros after
  the point restored (250 is 250.00, 456.2 is 456.20), both tested.

## Why the logistic baseline beat the selected LightGBM on staging

Staging served `er_visit_30d` from LightGBM with test ROC-AUC 0.6518 while `/models/metrics` showed
`baseline_auc` 0.7325 (acceptance report, 2026-12-02, staging model `20261129T024855Z-a230e92`). Findings, from the
code and from the local run above; the live model, its thresholds and its selection were not changed.

1. Selection used the right data. `train_target` in `app/ml/train.py` picks the candidate with the best ROC-AUC on
   the calibration slice (the 10% between train and test in time); test numbers play no part. Calibration method
   and the max-F1 threshold come from the same slice.
2. The two staging numbers are not like for like. `baseline_auc` (`metrics_view` in `app/main.py`) is the logistic
   candidate's raw test ROC-AUC, before any calibration. `auc` is the selected model after calibration. Isotonic
   calibration is a step function: fitted on a 1,000-patient slice it maps the test patients onto a few distinct
   scores, and tied scores lose ranking. Staging shows this on its own numbers: `care_need_30d` selected the logistic
   model itself, and its `auc` 0.6558 is 0.010 below its own `baseline_auc` 0.6658 (sigmoid calibration is strictly
   increasing and cannot change ROC-AUC, so this is isotonic). Locally, isotonic left 22
   distinct test scores for er_visit_30d (logistic 0.866 raw, 0.856 calibrated) and 10 for care_need_30d (0.732
   raw, 0.716 calibrated); sigmoid calibration kept all 2,000 and the raw AUC.
3. The calibration slice is too small to tell the candidates apart. Locally it held 44 ER positives; each
   candidate's calibration ROC-AUC has a 95% interval 0.11 to 0.13 wide (logistic 0.820, 0.747 to 0.876), while the
   candidates differ by 0.016 at most. After the new inputs LightGBM won selection by 0.0004 (0.8364 against
   0.8360) and then scored 0.024 below the logistic model on test (0.861 against 0.885). That is the staging
   pattern reproduced: the rule was applied correctly to validation data, and on validation LightGBM did score
   highest, but the margin was noise.
4. Not checked: the staging run's own calibration-slice numbers. `/models/metrics` does not expose the
   candidates' calibration ROC-AUC or the selected model's raw test ROC-AUC; both are in the run's metrics json on
   the Railway volume (`targets.er_visit_30d.candidates.*.calibration.roc_auc`,
   `targets.er_visit_30d.candidates.lightgbm.test.roc_auc`, `targets.er_visit_30d.calibration.method`), which this job
   did not read. How much of the 0.081 gap is calibration and how much is selection on staging is open.

Options for the owner (none implemented): show the selected model's raw test ROC-AUC next to `baseline_auc`; keep
the logistic baseline unless a tree model beats it on validation by more than a set margin; choose the candidate
by cross-validation on train plus calibration instead of one small slice; and let calibration choose isotonic only
when it does not lower validation ROC-AUC.
