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
