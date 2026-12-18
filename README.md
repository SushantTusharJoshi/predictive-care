# PredictiveCare

Predicts ER-visit and care-need risk for a patient, explains each prediction with SHAP, turns the explanation into a
checked plain-English note, and keeps a clinician in charge of every scheduling decision.

Live demo: [predictive-care.vercel.app](https://predictive-care.vercel.app)

> Synthetic data only. Not clinically validated and not for clinical use. Demo logins use synthetic data. Caregiver demo accounts act on their care teams; the admin sees de-identified data by MRN and never approves or overrides (`DEMO_FULL_ROLE`, default every demo account; `DEMO_READ_ONLY=true` makes every demo account view-only).

**Stack:** FastAPI, PostgreSQL 16, scikit-learn, XGBoost, LightGBM, SHAP, Groq or Amazon Bedrock, Next.js 15

---

## Architecture

```mermaid
flowchart LR
  UI["Next.js frontend<br/>predictive-care.vercel.app"] -->|JWT| API["FastAPI app.main"]
  API --> AUTH["auth.py<br/>roles, demo accounts"]
  API --> AUDIT["log_audit<br/>every patient-data access, allowed or refused"]
  API --> DB[("PostgreSQL<br/>synthetic patients")]
  API --> RISK["risk_model.py<br/>3 targets + per-patient SHAP"]
  RISK --> ART["artifacts.py<br/>sha256 checked before load"]
  TRAIN["ml/train.py<br/>cohort split by enrolment date"] --> ART
  DB --> TRAIN
  API --> NAR["narratives.py"]
  NAR --> CACHE["cache<br/>patient + model version + provider"]
  NAR --> PROV["llm_providers.py<br/>Groq, then Bedrock"]
  PROV --> GR["guardrails.py<br/>ApplyGuardrail in and out"]
  GR --> CHK["narrative_checks.py<br/>SHAP direction and order, safety rules"]
  CHK -->|fails or outage| TPL["template narrative"]
  CI["GitHub Actions<br/>lint, tests, narrative-eval with llm-eval-kit"] -.gates.-> API
  API --> OPS["ops routes: drift, retrain<br/>machine token; PSI, verified hot-swap"]
  OPS --> TRAIN
```

Drawn from the code in `backend/app`: every box is a module, and every arrow is a call in it.

## What it adds

- Time-honest risk models: train on older patients, choose and calibrate on the next slice, report once on the newest.
- A logistic regression baseline next to XGBoost, LightGBM and their ensemble, with the decision threshold chosen on
  held-out data.
- Versioned model files that the API refuses to load if their sha256 does not match.
- SHAP explanations for every prediction (the top 5 factors in plain words with a percent share, FR-3.4.4), and LLM
  narratives that are shown only if they agree with that SHAP output. The template narrative, shown when no LLM
  narrative passes, names the same top 5 with the same shares, largest first; eight features use wording the
  narrative checks accept ("Recent adherence (last 90 days)" for "Doses taken in the last 90 days", "Medicaid" for
  "Medicaid insurance"), and an uncalibrated score's template names the factors without shares, as it carries no
  percent at all. The clinician risk card names each factor in the same words (`narrative_label` on each factor,
  one source in `app/ml/explain.py`), and so does the CDS Hooks card; `label` keeps the plain label.
- A medication trust score and tiered reminders (15 minutes, 5 minutes, due, 10 minutes missed).
- A clinician gate: the system recommends, a physician or nurse on the patient's care team approves on the Approvals
  page. The admin never approves or overrides; demo caregivers act with their full role unless `DEMO_READ_ONLY=true`.
- Follow-up suggestions (FR-3.3.2): `POST /patients/{id}/schedule-recommendation` takes an optional
  `{"prediction_type": ...}` (one of the three targets; anything else is a 422, a target with no score a 404) and
  otherwise uses the highest-probability target. Visit type and window come from that target and its risk band
  ([services/recommendation_window.py](backend/app/services/recommendation_window.py)): ER high, urgent clinic in 1
  to 3 days; ER moderate or low, primary care in 3 to 7 or 7 to 14 days; 30-day care need high, moderate, low,
  primary care in 1 to 7 or 3 to 14 days or a telehealth check-in in 7 to 30; 90-day care need, primary care in 7 to
  30 or 30 to 60 days or a telehealth check-in in 30 to 90. For a role that sees predictions (physician) the reply
  carries the target, score, band, window and rule; a role without them (the coordinator) gets only the
  recommendation id, status, visit type and window, and may not name a target (403), since the window would reveal
  that target's band. It stays pending until a clinician decides. The specialty comes from the patient's unresolved
  diagnoses ([services/specialty.py](backend/app/services/specialty.py)): heart failure, atrial fibrillation,
  coronary disease and hypertension give cardiology, kidney disease nephrology, COPD and asthma pulmonology,
  diabetes endocrinology, depression and anxiety behavioral health, arthritis rheumatology; the most severe diagnosis
  wins, then the more acute condition; none matching gives null. It is stored with the recommendation
  (`recommended_specialty`, a nullable column added at startup) and shown, with the diagnosis it came from, only to
  roles that see diagnoses (physician and nurse; not the coordinator or the admin, whose replies and queue rows leave
  it out). Each risk card on the clinician patient page has a "Suggest follow-up" button that sends that card's
  target; it only creates the pending recommendation and never books a visit (FR-3.4.1), and it is disabled after a
  successful suggestion so a second click does not queue a duplicate.
- Every access to patient data, allowed or refused, is counted in audit_log (patient, search, stats, prediction,
  schedule, approvals, oversight, prescriptions, care-team alerts and `/audit` routes), with an `outcome` field; refusals under a
  flood share aggregated rows with a count. Enforced by tests.

---

## ML

### Data and labels

- Postgres tables seeded by `app.data.ingest_synthea` (Synthea CSVs, or `--fallback` for generated patients).
- Planted outcome signal: the generator draws encounter types at random, so on its own there is nothing to learn.
  `app.data.rearrange_outcomes` (run at the end of `--fallback`, or standalone on an existing database) keeps every
  encounter row, date and type count and only moves the acute types (ER, urgent care, inpatient) toward patients
  with a higher risk under a documented rule: age, chronic diagnoses (heart failure, COPD, CKD and diabetes weigh
  most), smoking, SDOH count, BMI extremes, and poor or erratic adherence from the adherence events. The rule uses
  only data from before the index date and never the archetype label. It is seeded and idempotent. The rule and
  its weights are in the module header and the [model card](docs/model-card.md).
- Index date = latest encounter minus 90 days. Features (17: demographics, insurance, diagnosis and medication
  counts, adherence now and a year earlier, response latency, vitals) use only events before it; labels use the
  30 or 90 days after it: `er_visit_30d`, `care_need_30d`, `care_need_90d`.
- Live demo database: 10,000 synthetic patients copied from a local synthetic 100K cohort, sampled only from
  patients that have visits, with a blended history length: 5,000 with 2 years of events, 3,000 with 5 years and
  2,000 with 1 year. Visit types were then rearranged by the planted-risk rule above (`rearrange_outcomes.py`).
  The live model was trained on it with `as_of` 2026-08-21 and index date 2026-05-23; serving and the drift check
  anchor features the same way as each other.
- Simulated clinic (`python -m app.sim.clinic`, [docs/ops/clinic-sim.md](docs/ops/clinic-sim.md)): moves the
  synthetic patients forward one day at a time after the data's end, add-only and seeded: dose reports, refills,
  vitals, booked visits attended or missed, a simulated wearables feed and outcome visits (ER, urgent care) drawn
  from the planted rule above, never from the model, with a modest documented drift (a seasonal adherence dip, a
  gradual decline and a slow SDOH shift). Simulated rows in existing tables are told apart by `app.sim.provenance`
  (seeded ids; days written before that are listed in `sim_rows`); the new tables carry `source = 'simulated'`.

### Splits, models, calibration

- Cohort split by enrolment date (the test set is the most recently enrolled patients over the same label window):
  patients sorted by enrolment date (first recorded encounter), cut 70/10/20 into train, calibration and test.
- Candidates fitted on train: logistic regression (baseline), XGBoost, LightGBM, and the average of the two tree
  models' log-odds (and the stacked meta-learner with `TRAIN_STACKED_CANDIDATE`, off; see
  [Training settings](#training-settings-all-off)).
- On the calibration slice only: pick the best ROC-AUC, choose isotonic or sigmoid calibration by cross-validated
  Brier (skipped, with the reason recorded, below 10 positives or negatives), and pick the F1-maximising threshold.
- On the test slice, once: ROC-AUC, PR-AUC, precision, recall, F1, Brier, reliability bins and ECE.
- Calibrated range per prediction (FR-3.1.3, FR-3.3.1; method and numbers in the
  [model card](docs/model-card.md#explanations)): a calibrated model keeps its calibration slice's raw scores and
  outcomes, and `/predict` returns `calibrated_range` with `p0` and `p1` by inductive Venn-Abers, shown on the risk
  card as "Calibrated range". The live model was trained before this, so until the next retrain the block has
  `p0` and `p1` null with the reason.

```bash
cd backend
python -m app.ml.train                                # from Postgres (DATABASE_URL_SYNC)
python -m app.ml.train --source memory --n 2000       # tiny in-memory run, no database
python -m app.ml.report data/models/metrics.json      # print the tables below
```

### Training settings (all off)

Three settings change what `python -m app.ml.train` and the weekly retrain train
([config.py](backend/app/config.py)). All three default to `false`. With
them unset, training output, model selection, `/predict`, the risk card and the nightly batch scores are
byte-identical to main before them: [test_training_settings_off.py](backend/tests/test_training_settings_off.py)
compares the metrics file, the pickled bundle and those serving outputs with main's own: byte for byte (sha256) on
every machine whose digests were recorded from main (macOS arm64 and the six CPU models seen on CI's Linux runners;
the models' floats depend on the CPU), and on any machine the targets, candidates, inputs and fields of every output. A change
reaches the API (and its retrains) at its next start; the CLI reads it on every run.

| Setting | When `true` |
|---|---|
| `TRAIN_HORIZON_TARGETS` | Training also fits `care_need_7d`, `care_need_14d`, `er_visit_7d` and `er_visit_14d` ([ml/horizons.py](backend/app/ml/horizons.py): the live label definitions over 7 and 14 days, labels from the same index date) through the live targets' selection, calibration, threshold, interval and promotion gate. `/predict`, the risk card and the nightly batch scores then show them; the risk card marks them as for review only, with no follow-up, rating or override, and the admin metrics page lists them. Alerts, drift (PSI, AUC and CBPE checks), the quarterly bias audit, follow-up suggestions, overrides, ratings, the patient list's risk and sorting, and the care team's top risk keep the three live targets ([main.py](backend/app/main.py) `live_targets_only`). Roles are unchanged: caregivers see no score. The CDS Hooks service lists every served score, so it adds a card per horizon too. The first retrain with it has no current horizon model, so the gate notes those targets and judges the live ones; turning it off again leaves the horizons out of the next comparison (`promotion.horizons_not_trained`) rather than keeping the current model on every retrain. |
| `TRAIN_SERVING_INPUTS` | Every model trains on the 33 servable inputs (`train.SERVING_INPUT_COLS`: the 17 live ones plus the 16 candidate history, missed-appointment and trend inputs). Postgres only; the in-memory cohort is refused. The training frame, the drift reference and the override label rows get the candidate inputs from the builders serving uses (PR #144), and serving computes them once a served model reads one. The promotion gate scores the current model on its own inputs: a current model on the 33 meets a frame that has them even after training goes back to the 17 (main stopped that retrain with an error; the one change with the settings off, and it needs a model trained with this setting on). |
| `TRAIN_STACKED_CANDIDATE` | Every target's candidates also include the stacked meta-learner (`train.fit_stacked`, PR #142: a logistic regression on the logistic, XGBoost and LightGBM log-odds, weighted by 5-fold out-of-fold fits on the training slice; override label weights reach those fits too). Selection is unchanged (best calibration-slice ROC-AUC, a tie to the simpler candidate), so it is served only when it wins. Fitting takes about six times as long per target. |

### Metrics (synthetic data, planted signal)

Read these as a check that the pipeline recovers a known, planted signal. They say nothing about clinical
validity: the patients are synthetic and the link between features and outcomes was put there by the rule above.

Demo model `20261128T015035Z-nogit` (live until the retrain of 2026-11-30), from the metrics file on the Railway models volume
(`metrics-20261128T015035Z-nogit.json`), trained on the 10,000-patient database above. Source Postgres, `as_of`
2026-08-21, index date 2026-05-23, features strictly before the index date. The calibration slice chose the model,
the calibration and the threshold; the test slice was read once. F1 is at that chosen threshold, not at 0.5.

Newer models are live now: on 2026-12-02 `GET /health` reported `20261130T203047Z-nogit` on production (from the retrain workflow run of 2026-11-30 20:30 UTC; its metrics file is not copied here yet) and `20261129T024855Z-a230e92` on staging, whose `/models/metrics` gave test ROC-AUC 0.652 (er_visit_30d, LightGBM), 0.656 (care_need_30d, logistic regression) and 0.659 (care_need_90d, logistic regression). `/health` and `/models/metrics` are the source for the live version and its numbers.

| Target | Selected | Calibrated | Test ROC-AUC | F1 | Threshold | Brier |
|---|---|---|---|---|---|---|
| er_visit_30d | LightGBM | yes | 0.657 | 0.212 | 0.061 | 0.082 |
| care_need_90d | logistic regression | yes | 0.659 | 0.453 | 0.178 | 0.208 |
| care_need_30d | LightGBM | yes | 0.624 | 0.261 | 0.067 | 0.112 |

All three targets are calibrated, so the app shows their scores as a percent; an uncalibrated target would show a
rank, not a percent.

History: the earlier 1,000-patient run (version `20261127T205414Z-e025414`,
[docs/metrics/postgres-1000-planted.json](docs/metrics/postgres-1000-planted.json)) reached test ROC-AUC 0.829 /
0.681 / 0.640 on a 200-patient test slice with 9 to 32 positives, too few for stable numbers; before the outcome
rearrangement the same database scored at chance
([docs/metrics/postgres-1000-before.json](docs/metrics/postgres-1000-before.json)).

Sanity check without the database, from [docs/metrics/memory-sanity-20k.json](docs/metrics/memory-sanity-20k.json)
(`python -m app.ml.train --source memory --n 20000`, outcomes drawn from a logistic function of the features):
test ROC-AUC 0.689 / 0.691 / 0.695 for the three targets, with sigmoid calibration lowering ECE to 0.014 / 0.021 /
0.017.

Fairness: each run reports error rates per adherence archetype on the test slice (admin page, Bias Audit tab). The
planted rule makes poor adherence a risk factor, so that group is flagged more often by design.

Bias audit (NFR-4.1.5, `bias_audit` in [ml/train.py](backend/app/ml/train.py)): each run also reports the same rates
and ROC-AUC by age band (under 45, 45 to 64, 65 to 79, 80 and over), gender (from the model's `gender_m`: M, or not M
for female or not recorded) and insurance type (medicaid, medicare, private, uninsured, or employer, other or not
recorded), on the test slice (`targets.<target>.bias_audit` in metrics.json, shown on the Bias Audit tab). Every pair
of groups in one dimension whose AUC differs by more than 0.05 is flagged for a bias review; a group needs 20
positives and 20 negatives for a stable AUC and is marked, not compared, otherwise. It is reporting only: it runs
after the model, calibration and threshold are chosen and nothing reads it back (a test trains with and without it
and gets the same choices). The live model was trained before it existed, so its metrics have no `bias_audit` until
the next training run, and the tab says so. Race and ethnicity (`patients.race`, `patients.ethnicity`) are audit
groups from the Postgres training frame (not model inputs, and not in the groups the promotion gate compares, so the
gate is unchanged); `review_flags` lists each pair above 0.05 in words for the bias review. A race or ethnicity group
under 11 patients shows its name only ("fewer than 11"): no counts or rates (small-cell suppression).

### Research seeds: fairness rates by group and a note on the risk card

Small features inspired by papers, not FRD items; none of them changes a threshold, the model, model selection or the
promotion gate.

Selection rate and true positive rate (`parity_gaps` in [ml/train.py](backend/app/ml/train.py)): next to each
dimension of the bias audit (age band, gender, insurance type and, when the frame has them, race and ethnicity; not
the adherence archetype, a behaviour group with its own fairness table),
`dimensions.<dimension>.parity` holds each group's selection rate (share flagged at the target's threshold,
demographic parity) and true positive rate (share of actual cases flagged, equal opportunity), read from the same
group rows as the audit. Per dimension it keeps the largest gap for each rate between groups with at least 30
positives, flagged above 0.05 (the NFR-4.1.5 number); `parity_flags` lists those in words. A group with fewer than 30
positives shows "too few cases" and no rate. The existing audit fields, `review_needed` included, are unchanged.
Shown on the admin Bias Audit tab under each target's audit ([components/admin/ParityAudit.tsx](frontend/components/admin/ParityAudit.tsx));
a model trained before this report shows a note instead.

Fairness note on the risk card ([ml/fairness_note.py](backend/app/ml/fairness_note.py),
[components/clinical/FairnessNote.tsx](frontend/components/clinical/FairnessNote.tsx)): each prediction carries
`fairness_note`, read from the loaded model version's bias audit. The patient's group in each dimension (age band,
gender and insurance type from the model inputs; race and ethnicity from the patient record on the record page) is
looked up in that target's audit; a group with a stable AUC more than 0.05 below the target's overall test AUC shows,
next to the SHAP factors, "This model is less accurate for <group> (AUC x vs y overall). Weigh this prediction with
care." A group without a stable AUC (fewer than 20 positives or 20 negatives) gives no note. A model with no bias audit
shows "Not audited for this model version"; the live model was trained before the audit existed, so that is what it
shows until the next training run. The note is part of the prediction, so it follows the risk card's role rules: the
physician and the admin see it (the admin still without SHAP detail), other roles get no predictions. It names a group
and two AUCs, never the patient.

Research directions:
- Behzad, Singh, Ripa, Mueller, "FairPlay: A Collaborative Approach to Mitigate Bias in Datasets for Improved AI
  Fairness", ACM CSCW 2025 (PACM HCI, [arXiv 2504.16255](https://arxiv.org/abs/2504.16255)): a tool where several
  stakeholders debias a dataset together without one agreed definition of fairness; in user studies they reached
  consensus in about five rounds. We built: selection rate and true positive rate gaps side by side with the AUC
  audit, so more than one definition of fairness is on the table.
- Kaufman, Endres, Bearfield, Brun, "Your Model Is Unfair, Are You Even Aware? Inverse Relationship Between
  Comprehension and Trust in Explainability Visualizations of Biased ML Models", 2025, arXiv preprint
  ([arXiv 2508.00140](https://arxiv.org/abs/2508.00140)): across five explanation tools (SHAP among them), users who
  understood a biased model better trusted it less, because clearer views made the bias visible. We built: the fairness gaps on the admin
  page (and, below, a note next to the SHAP factors on the risk card).

### Real-data benchmark (UCI Diabetes 130-US Hospitals, de-identified)

A separate track runs the same machinery (four candidates, model, calibration and threshold chosen on the
calibration slice, test read once) on a public de-identified dataset: UCI dataset 296, 101,766 encounters of
patients with diabetes at 130 US hospitals, 1999 to 2008, CC BY 4.0 (Clore, Cios, DeShazo and Strack, 2014,
[doi:10.24432/C5230J](https://doi.org/10.24432/C5230J)). Label: readmitted within 30 days (`<30`). The split keeps
all encounters of a patient (`patient_nbr`) in one slice. The live demo model is unchanged and the data are never
committed.

```bash
python -I backend/scripts/uci_diabetes.py fetch --dest DATA_DIR   # one fixed URL, sha256 checked, extracted
python -I backend/scripts/uci_diabetes.py run --data DATA_DIR     # rewrites docs/benchmark/uci-diabetes.md
```

99,340 encounters of 69,987 patients (discharges to hospice or death removed), positive rate 11.4%. Selected
model: XGBoost + LightGBM ensemble with sigmoid calibration, test ROC-AUC 0.641 (95% patient bootstrap 0.626 to
0.656), PR-AUC 0.199, F1 0.256 at threshold 0.130, Brier 0.095 (0.098 for the base rate), ECE 0.005. The four
candidates land within 0.635 to 0.641, inside the 0.58 to 0.67 that published predictive work on this dataset
reports. This shows the pipeline on real de-identified data; it does not show clinical value. Full report, column
mapping and sources: [docs/benchmark/uci-diabetes.md](docs/benchmark/uci-diabetes.md).

### Model lifecycle

- Deploy: automatic after the CI workflow (lint, test, test-rx, test-postgres, test-frontend, narrative-eval) passes
  on a push to `main` (see [Deploy](#deploy)).
- Drift: nightly check, PSI and a KS test on every feature and every target's score, against a baseline built from
  the same population the live check scores, plus an AUC-drop check once labelled outcomes exist; results go to the
  Monitor workflow's job summary. Any flag opens the drift issue; only PSI drift starts a retrain.
- Retrain: weekly, and also when the drift check reports `drift`.
- Clinician overrides: evaluation feedback below 200; from 200, down-weighted training labels only where no observed
  outcome exists yet. Every retrain is promoted only if it passes the held-out outcome and bias gate against the
  current model (see [Retraining](#retraining)).

Details, limits and the reliability numbers: [model card](docs/model-card.md).

---

## Narratives

| Layer | What happens | Code |
|---|---|---|
| De-identification | Names, birth date, address, ZIP and IDs removed; insurance mapped to a fixed list | `middleware/hipaa.py`, `services/narratives.py` |
| Guardrails (input) | Bedrock ApplyGuardrail on the prompt when `GUARDRAIL_ID` and `GUARDRAIL_VERSION` are set | `services/guardrails.py` |
| Provider chain | `NARRATIVE_PROVIDER=groq` (default) or `bedrock`; the other is the fallback; then the template | `services/llm_providers.py` |
| SHAP check | Every feature named must be in the patient's top 5 SHAP features, same direction, in size order; no out-of-model terms | `services/narrative_checks.py` |
| Rules | Never dosing advice, a diagnosis or causal wording | `services/narrative_checks.py` |
| Guardrails (output) | ApplyGuardrail on the narrative | `services/guardrails.py` |
| Cache and caps | Keyed by patient, model version and provider; daily caps on Bedrock and Guardrails calls | `services/narratives.py`, `services/guardrails.py` |
| Clinician gate | Narratives never act; scheduling needs a clinician through `/schedule/{id}/action` | `main.py` |

Any "no" returns the template, which is built from the same SHAP list. The response says which one you got
(`narrative_source`).

CI runs an [llm-eval-kit](https://github.com/SushantTusharJoshi/llm-eval-kit) suite
([backend/evals/](backend/evals/)) on every pull request: strict safety and SHAP cases plus quality cases within a
tolerance, with the mock provider, and a seeded-bad suite that must fail. With a `GROQ_API_KEY` secret it also runs
the suite on Groq.

Status: on 2026-11-27 the CI eval ran the suite live on Groq (`openai/gpt-oss-120b`, through llm-eval-kit): 9/9
cases passed, estimated cost $0.0004, and after the fix below all three narratives pass the exact SHAP check. The
app's own Groq call path, Bedrock and Guardrails are tested with stubs (including botocore's Stubber); live Bedrock
and Guardrails calls are implemented but unverified.

### Synthetic prescription images

[data/prescriptions/](data/prescriptions/) holds labelled synthetic prescription images, marked "SYNTHETIC - NOT A
VALID PRESCRIPTION". The generator
([backend/app/data/prescriptions/](backend/app/data/prescriptions/), Pillow) draws drugs, doses and patient pseudonyms from the
app's synthetic catalogue and writes a ground-truth JSON per image plus `manifest.jsonl`, with four classes: `valid`,
`needs_clarification`, `unsafe_dose`, `expired`. The full set is 60 images; 15 are committed to stay under 25 MB, and
the fixed seed regenerates the rest. Handwritten values can also be drawn in 17 real handwriting fonts (OFL and Apache 2.0, licences beside them in [fonts/](backend/app/data/prescriptions/fonts/README.md)), 12 for training and 5 held out for evaluation.

`POST /prescriptions/classify` (pharmacist and physician, permission `classify_prescriptions`, 20/minute) takes one
PNG, JPEG or WebP of at most 5 MB, classifies it with a local trained reader plus deterministic rules
([backend/app/ml/rx/](backend/app/ml/rx/), CPU only, no network) and never stores the image; the audit row holds
the label, confidence, provider, byte count and format, never the image or the fields read from it. Our own form is
read at its fixed row positions; photos and other layouts go through a page finder and a reader that finds the rows
by their printed labels ([docs/rx/layouts.md](docs/rx/layouts.md)), and each field comes back as read, unsure or
unreadable. An Amazon Nova reader is stubbed and stays off unless `RX_NOVA_ENABLED=1`, `RX_BEDROCK_MODEL_ID` and AWS
credentials are all set; it is not wired yet, so the local reader always answers. Method, rules and held-out results:
[docs/rx/](docs/rx/). The dose table is illustrative, not clinical guidance.

---

## Privacy controls (HIPAA-aligned)

Design controls, not a compliance claim: a real deployment would also need a business associate agreement, a risk
assessment and written policies.

- Every access to patient data, allowed or refused, is in audit_log (user, role, patient, time, IP) on the
  patient, search, stats, prediction, schedule, approvals, oversight, prescriptions and `/audit` routes, including
  the admin's own reads of `/audit` (all paths in `PHI_PATHS`, [middleware/hipaa.py](backend/app/middleware/hipaa.py)).
  Routes log their successes, one row per request. A middleware in `main.py` records refused and failed attempts,
  with action `access_<outcome>` and `details.outcome` set to `unauthenticated` (401), `denied` (403), `not_found`
  (404), `invalid` (422), `rate_limited` (429), `rejected` (other 4xx) or `error` (5xx); successful `/audit` reads
  carry `outcome: allowed`. Only the route template, method and status are stored, never request bodies or PHI
  values; a patient-data path that no route matches is stored as its prefix (`/patients (no matching route)`),
  never as the raw path the caller wrote. [Tests](backend/tests/test_audit_coverage.py) fail if a route forgets its success row or a refusal is not
  recorded. `/models/metrics` and `/hipaa/data-flow` return no patient data and are not logged.
- The trail stays complete but bounded under a flood ([data/audit_store.py](backend/app/data/audit_store.py)).
  Each row has an `event_count`, the number of requests it stands for, so `SUM(event_count)` is the number of
  requests and no refusal is dropped without being counted:

  | Response | What is written |
  |---|---|
  | 2xx (allowed) | One row per request, unchanged |
  | 429 | One aggregated row per identity, method, route template and minute; its count goes up by one for each 429 |
  | 401, 403, 404, 422 and other 4xx | One row per request (with the patient id) for the first 30 refusals per identity per minute (`AUDIT_REFUSAL_BUDGET_PER_MINUTE`), counted across all routes; after that, one aggregated row per identity, method, route template, status and minute counts the rest of that minute |
  | 5xx | One row per request, unchanged |

  The identity is the account (verified JWT subject) for a signed-in caller and the client address for an
  anonymous one, as the rate limiter counts them. Aggregated rows carry `details.aggregate` (`minute` for 429s,
  `suppressed` past the budget, which also gives `details.budget`), `details.window_start` (the UTC minute) and no
  patient id, since one row can cover several patients; the audit view shows their `count`. Both counts are
  Postgres upserts (`INSERT ... ON CONFLICT DO UPDATE ... RETURNING`) in the same transaction as the row they
  decide on, so concurrent requests and several processes share one count. The per-identity budget counts live in
  `audit_refusal_budget`, keyed by a sha256 of the identity (no username or address in that table), and windows
  older than 5 minutes are deleted. [Postgres tests](backend/tests/test_audit_flood_pg.py) run the upserts
  concurrently and send 1,000 rate-limited requests through the API: one row, count 1,000.
- De-identification before any LLM call, and a fixed list for the only free-text field that reaches a prompt.
- Roles, care teams and field-level visibility (PC-R1), enforced server side in
  [services/visibility.py](backend/app/services/visibility.py) on every patient route. Patient data is visible to
  caregivers on the patient's care team; everyone else gets a narrower view or a 403.

  | Role | Which patients | Sees | Can do (permissions) |
  |---|---|---|---|
  | physician | care team | full clinical record, predictions, SHAP, narratives, trust scores, similar patients (no names) | `approve_recommendations`, `override_predictions`, `record_responses`, `create_recommendations`, `create_patients`, `classify_prescriptions`, `check_interactions`, `acknowledge_alerts`, `verify_doses` |
  | nurse | care team | full clinical record and the risk score and band (in the approvals queue and patient detail); no model explanations or the separate trust-score page | `approve_recommendations`, `record_responses`, `acknowledge_alerts`, `verify_doses` |
  | pharmacist | all (pharmacy is shared) | MRN, name, date of birth, age, gender, insurance, archetype, medications, adherence, refills, `/pharmacy/inventory`; no diagnoses, labs, vitals, encounters, notes, contact or predictions | `flag_refills`, `classify_prescriptions`, `check_interactions` |
  | coordinator | care team | MRN, name, date of birth, age, gender, insurance, contact (address, phone, email), upcoming visits; no diagnoses, labs, vitals, medications, SHAP or risk | `create_recommendations`, `schedule_visits`, `acknowledge_alerts` |
  | admin | all, de-identified | MRN, age, gender, insurance, race, ethnicity, BMI, smoker, SDOH count and factors, archetype, risk probabilities; `/stats`, `/audit`, `/oversight`, `/models/metrics`, `/staff/invites`, and `GET /schedule/pending` de-identified (MRN and risk only) | `flag_decisions`, `view_audit`, `invite_staff`; never approves, rejects or overrides |
  | patient | own record only | own MRN, name, date of birth, contact, age, gender, insurance, medications, adherence, upcoming visits (`/patients/me`) | `record_responses` for own doses |

  The coordinator's visit window shows urgency by design; scores, bands and percents stay hidden.

  `/stats` (totals and model metrics, no patient rows) is limited to physician, nurse and admin.

  `GET /patients` sorts by a column (`sort_by` from an allowlist) or, for the roles that see model risk (physician
  and admin), by a model target (`sort_by=er_visit_30d`, `care_need_30d` or `care_need_90d`; FR-3.3.1); any other
  role gets 403 for a target. A risk sort orders every patient the caller may list, not one page: the scores come
  from the alert sweep's features and models (newest `DRIFT_MAX_PATIENTS`), computed once per model version and
  kept for 4 hours, and patients without a score (sign-up patients, or beyond that sample) come last. The first
  risk sort after a deploy or retrain waits for that scoring. The rows follow the same rules as before: only the
  admin's rows carry risk numbers, and the admin's rows stay MRN only.

  Two more sorts (FR-3.3.1), each for the roles that already see the value: `sort_by=adherence_rate_90d` (the
  90-day adherence rate the models read, from the same cached live features; `view_adherence`: physician, nurse,
  pharmacist) and `sort_by=trust_score` (each medication's latest trust score, the lowest per patient;
  `view_trust_scores`: physician). Other roles get 403, patients without a value come last, and the list page offers
  each option only to a role that holds it. The adherence sort reads the same cached population scoring as the risk
  sort, so on a cold cache (after a deploy or retrain) its first request runs that scoring, models included, and
  waits for it; no model output reaches the reply. The trust sort reads only the listed patients' `trust_scores`
  rows (indexed by patient and medication, not by time).

  Risk bands on the list (FR-3.3.1): physician and admin rows carry `stored_risk`, each target's nightly stored
  score ([Nightly batch scores](#nightly-batch-scores-nfr-442)) as the risk cards' band (high above 0.7, moderate
  above 0.4, otherwise low, from `services/risk_bands.py`), with the model version and scored time; the reply's
  `stored_risk_status` is `ok`, or `unavailable` when the scores could not be read. The band is read from
  `patient_scores` only, so the list runs no model, feature query or population load for it, and the physician's
  rows still carry no risk numbers. A patient with no stored score gets `stored_risk: null` and the page says "Not
  scored yet"; a score its model flagged uncalibrated gets no band ("No band (uncalibrated score)"), as on the
  patient page. The scored date is shown as a UTC date. Nurse, coordinator and pharmacist rows have no `stored_risk` field, and the admin's rows stay MRN
  only. The patients page shows the column "Nightly risk band" after the name, one band per line, so it reads on
  a 375 px screen.

  Each physician, nurse and coordinator demo account has a care team from `care_team`, filled by a seeded hash of
  the patient ID (`python -m app.data.assign_care_teams`, idempotent; it creates no patient data). A patient outside
  the caller's scope gets 403, the same answer as a patient that does not exist, and the audit middleware logs it as
  `access_denied`. Fields leave the server through an allowlist by field group, so a new column stays hidden from
  every limited view until it is classified. `GET /auth/me` returns the caller's permissions and visibility policy.
- Role portal (PC-R1 screens): after sign-in each role lands on its own home (`/portal/patient`, `/portal/care-team`
  for nurses and physicians, `/portal/pharmacy`, `/portal/coordinator`, `/portal/admin`), and the nav shows only the
  items its permissions from `GET /auth/me` allow. The screens never decide access: a refused call (403) shows a
  short message. Two actions live in [routers/portal.py](backend/app/routers/portal.py), both audit-logged:
  `POST /patients/{id}/refill-flags` (`flag_refills`, a row in `refill_flags` with a fixed issue code; the optional
  note never reaches the audit row) and `POST /schedule/{rec_id}/visit-date` (`schedule_visits`, approved
  recommendations only, stored in `scheduled_visits`). `GET /schedule/care-team` gives the coordinator name,
  contact and upcoming visits for the care team, redacted to the contact_scheduling view.
- Drug label interaction check: `GET /patients/{id}/interaction-check` (`check_interactions`: pharmacist and
  physician; [routers/interactions.py](backend/app/routers/interactions.py),
  [services/fda_labels.py](backend/app/services/fda_labels.py)) takes the patient's active medicines and, for each
  pair, says whether one's FDA label "Drug interactions" text names the other (generic name, its class from
  `med_knowledge.py`, or a name labels use for that class, `LABEL_CLASS_TERMS`, each seen in a real label), with
  one sentence (prose before table rows, then the strongest label wording, interaction statements before trial
  narrative; a mention only inside a data table says so and points to the label), the label's set id, date and
  DailyMed link. A "Label wording" column gives each found pair the strongest fixed phrase in the quoted sentences
  of both labels (Contraindicated, Avoid, Severe, Monitor, Adjust dose, else Mentioned; a table-only mention is
  Mentioned), marked in the excerpt: label wording, not a clinical grade. Labels come from openFDA
  (`api.fda.gov/drug/label.json`): only generic drug names are sent, never a patient identifier, and each label is
  cached in process for 24 hours. A text match only: no severity, never "safe". openFDA down or timing out is a
  503 ("Label check unavailable"). Optional `OPENFDA_API_KEY` raises openFDA's limits; it is never logged. The
  pharmacy page also links to the Drugs.com checker at its fixed URL, with no patient data in it.
- HIPAA-aligned de-identification for admin (a design control, not HIPAA compliance): the medical record number
  (`patients.mrn`, `PC-0000001`, unique, assigned in a stable order by `python -m app.data.assign_mrn` and at
  startup) is the only patient identifier in admin responses: lists, search, detail, predictions, the approval
  queue and the audit view. No internal UUID, name, date of birth, address, phone, email, free-text notes or SHAP
  values. The admin addresses patients by MRN only, searches by MRN only, and lists are never ordered by name. In
  the audit view a patient login appears as `patient <MRN>`, and only fixed `details` keys are shown.
- Email is contact data in `patient_accounts` (unique, lowercased, `email_verified_at` empty until verified):
  visible to the care team, the coordinator and the patient, never to the admin or pharmacist. Demo patient
  emails use the reserved `example.test` domain.
- Every staff write route needs an action permission as well as an allowed role; route role lists come from
  `ROLE_PERMISSIONS` through `roles_with`. The exceptions act only on the caller's own account or a single-use token:
  a patient's own notification preferences, sign-up, password reset, invite acceptance and unsubscribe. Demo accounts
  use synthetic data and act with their full role when listed in `DEMO_FULL_ROLE` (default: every demo account);
  `DEMO_READ_ONLY=true` makes every demo account view-only.
- JWT on every patient endpoint; CORS with credentials only for `FRONTEND_URL`; generic error bodies. A token of an
  invited staff or sign-up account carries the account's `token_version` and is refused once a password reset
  moves it on; a demo token is refused once its name is no longer a demo login (`DEMO_LOGINS` turned off). A 422 on
  `/auth`, `/onboarding` and `/staff/invites` names the field and the rule, never the submitted value.
- The frontend sends a Content-Security-Policy (`frame-ancestors 'none'`, scripts from its own origin, requests to
  its own origin and `NEXT_PUBLIC_API_BASE` only), `X-Frame-Options: DENY`, `nosniff` and `Referrer-Policy:
  no-referrer` on every page ([frontend/next.config.js](frontend/next.config.js)).

Model card: [docs/model-card.md](docs/model-card.md). Security findings and status: [SECURITY.md](SECURITY.md).

---

## Staff invitations

An admin adds clinical staff from `/admin/invites`; nobody else can (permission `invite_staff`, admin only). Only a
real admin sends or revokes invites: a configured `AUTH_USERS` login with the admin role, or an invited staff account
stored with the admin role (none can exist today, admin is not invitable). The demo admin may open the page and list
invites, but create and revoke answer the generic 403, so the public demo cannot create real logins or send mail.

1. The admin enters an email, a role (`physician`, `nurse`, `pharmacist` or `coordinator`; never `admin` or
   `patient`) and, optionally, care-team patients by MRN and/or "same team as" an existing staff username.
   `POST /staff/invites` stores a single-use token (sha256 only) that expires in 48 hours, emails the link, and
   writes an `invite_staff` audit row with an email pseudonym, the invite id, the role, the number of MRNs and
   whether it copies a team (`same_team`), never the token. The audit view shows all but the pseudonym.
2. `GET /staff/invites` lists invites with the email masked (`n***@clinic.example`), role, MRNs, status
   (`pending`, `accepted`, `expired`, `revoked`), for an accepted invite that copied a team how many of those
   patients are pending, confirmed and declined, and `can_send` (false for the demo admin, whose page then says
   that sending is off instead of offering the form); `POST /staff/invites/{id}/revoke` revokes a pending one.
3. The invitee opens `/invite/accept?token=...`. Opening the link calls nothing (link scanners); pressing
   Create account sends the token and a password (at least 12 characters, bcrypt with the shared
   `CryptContext`) to `POST /staff/invites/accept`. That creates a `staff_accounts` row (username = lowercased
   email, role, password_hash, created_at, invited_by) with exactly the invited role, adds the `care_team` rows
   for the MRNs, and uses the token up. Patients of a copied team ("same team as") are not added: they wait in
   `care_team_requests` (the accept audit row carries `pending_count`).
   A physician on each such patient's care team sees the request in a "Care team confirmations" panel on
   `/portal/care-team` (`GET /staff/care-team-requests`) and confirms or declines it
   (`POST /staff/care-team-requests/{invite_id}/confirm` or `/decline`). Confirm adds the `care_team` rows for that
   physician's patients; each decision is decided once and writes a `confirm_care_team` or `decline_care_team`
   audit row (invite id, count). The admin cannot decide (no `confirm_care_team` permission), nor can a demo
   physician login (its password is public; it sees the requests with the email masked) or the new account itself.
4. The account signs in on the normal login page through `/auth/login`: the staff lookup runs before the
   patient sign-up lookup, and only the four invitable roles can log in this way. Visibility is the role's usual
   scope, so a physician, nurse or coordinator sees only its care team.

The admin stays de-identified: this flow shows MRNs only, never patient names or clinical data. An address that
already has an account or a pending invite gets the same answer as a new one, and an unknown, used, revoked or
expired token gets one generic answer. Tokens and passwords never appear in responses, logs or audit rows; the
one exception is `EMAIL_PROVIDER=console` (the demo), where the create response carries the link so the admin
page can show it on screen. SMTP, SES and the other providers email it instead. Set `STAFF_INVITE_URL`
(default `http://localhost:3000/invite/accept`) to the deployed `/invite/accept` page.

## Family caregiver portal (FR-3.3.5)

A patient can give a family member or other caregiver read-only access to three things: upcoming medication reminders,
adherence rates and approved upcoming visits. The `caregiver` role is a family caregiver, not a clinician (elsewhere in
this README "caregivers" on a care team means staff). Code: [routers/caregivers.py](backend/app/routers/caregivers.py),
[services/caregivers.py](backend/app/services/caregivers.py), [data/models_caregivers.py](backend/app/data/models_caregivers.py).

The consent record is a row in `caregiver_links`, and only the patient creates one. Both tables are new (additive):
`caregiver_links` (patient, invited address, sha256 of the token, created, expires, accepted with the caregiver's
login, revoked with who revoked it) and `caregiver_accounts` (login name = the invited address, bcrypt password hash,
token version).

| Step | Route | Who | Rule |
|---|---|---|---|
| Invite | `POST /patients/me/caregivers` `{email}` | a real patient | Single-use token, 72 hours, link emailed (`CAREGIVER_INVITE_URL`, default `http://localhost:3000/caregiver/accept`). At most 5 open (pending or active) links per patient, 10 invites per hour. An address that already belongs to a staff, patient or configured login gets the same answer and nothing is stored or mailed. The email names no patient |
| List | `GET /patients/me/caregivers` | the patient | Its own links: address, status (`pending`, `active`, `expired`, `revoked`), dates, `revoked_by` (`patient`, `admin` or `caregiver` once a link has ended, else null), and `can_manage`. The patient's home shows a link the caregiver ended as "Ended by the caregiver on" its date |
| Accept | `POST /auth/caregiver-invites/accept` `{token, password}` | anyone with the link | Creates the caregiver account on first use (password at least 12 characters); a caregiver who already has an account (invited by another patient) enters that account's password instead; a wrong one counts as a failed sign-in of that account (the same per-account limit as `/auth/login`, then 429). Unknown, used, revoked and expired tokens get one answer. Under `/auth`, so a 422 never echoes the token or password |
| Revoke | `POST /patients/me/caregivers/{id}/revoke` | the patient, its own links | Pending or active. Takes effect on the caregiver's next request: every caregiver request reads the link again |
| Revoke | `GET /caregiver-links`, `POST /caregiver-links/{id}/revoke` | a real admin | The list is de-identified (MRN, masked address, status). The demo admin may list, not revoke |
| End | `POST /patients/me/caregiving/{id}/end` | a real caregiver, its own active links | Takes effect at once; the patient sees the link as ended by the caregiver, with the date, and the admin list shows `revoked_by` = `caregiver`. An unknown id, another caregiver's link, a pending invitation and a link already ended all get one 403. The demo caregiver may not end its link (its login is public) |
| Read | `GET /patients/me/caregiving` | caregiver | Patients with an active link to it: link id, patient id, first name, and `can_end` (false for the demo caregiver) |
| Read | `GET /patients/{patient_id}/caregiver-summary` | caregiver with an active link to that patient | `reminders` (medication name and time of each active medication's reminders), `adherence` (taken rate over 7, 30 and 90 days and a 30-day rate per active medication, anchored on the patient's latest answer, `as_of`), `upcoming_visits` (approved, modified and self-reported visits whose date or window is not over; a pending recommendation is a model suggestion no clinician approved, so it is left out) |

Never shown to a caregiver: risk scores, trust scores, SHAP, diagnoses, prescriptions, notes, dosages, answers or
reasons, or any other patient. The role has no patient scope in [visibility.py](backend/app/services/visibility.py), so
every other route answers 403: `test_caregiver_route_walk` in [test_caregivers.py](backend/tests/test_caregivers.py)
calls every route of the app with a demo and a real caregiver session and fails if anything but the two caregiver
reads, `GET /auth/me` and `GET /auth/mfa/status` (account fields only) answers 200, or if a route that refuses an
anonymous caller with 401 answers the caregiver with anything but 403.

A caregiver's address counts as taken for staff invites and patient sign-up, so a later account cannot shadow the
caregiver login. Sign-in: caregivers are not staff, so they follow the patient rules: password on `/auth/login`, no two-factor step
(`caregiver` is not in `MFA_ROLES`). A caregiver session is checked against `caregiver_accounts` on every request, so it
ends when the account's token version moves on.

Audit: `invite_caregiver`, `accept_caregiver_invite`, `accept_caregiver_invite_failed` (with the outcome), `revoke_caregiver`, `end_caregiver_link`, `list_caregivers`, `list_caregiver_links`,
`view_caregiver_patients` and `view_caregiver_summary` (with the patient id, which the admin's audit view shows as the
MRN). Details carry the link id, an email pseudonym, the status and row counts; log lines carry the link id and the
pseudonym. Never an address, a name, a medication, the token or the password. Refused caregiver reads under
`/patients` are recorded by the audit middleware like every other refusal. The admin's audit view (`GET /audit`) shows a
caregiver's login (an address) as `caregiver <pseudonym>`, the same pseudonym the log lines use; staff logins show as
before ([test_caregiver_audit_mask.py](backend/tests/test_caregiver_audit_mask.py)).

Demo: `caregiver1` is a demo login linked to `patient1`. It signs in through the demo email form like every other
demo account (`/auth/login` refuses it while demo logins are on). Its consent record is written once, the first time
either demo login opens its page; a link revoked later by a real admin stays revoked. The demo patient sees the link
(address masked) but cannot invite or revoke: its login is public, so it could otherwise send mail or end the demo.

Screens: the patient's home (`/portal/patient`) has a "People who can see my reminders" card to invite by email and
remove access (with a confirmation); the caregiver's home is `/portal/caregiver` ("My family": reminders, rates and
visits, a picker when more than one person shared, and "You no longer have access" once a link is revoked); the
emailed link opens `/caregiver/accept`, which sends nothing until the button is pressed. Tests:
[caregiver-portal.test.tsx](frontend/__tests__/caregiver-portal.test.tsx).

Password reset: a caregiver account resets through the same routes, pages, answers and limits as a patient account
(`POST /auth/password-reset/request` and `/confirm`, see [Notifications](#notifications)); the reset row names the
account `caregiver:<address>`, so a confirm writes only to `caregiver_accounts`, and the account's `token_version` moves
on, so older caregiver sessions get 401. The demo caregiver is never resettable. The accept page links to
`/reset-password` after a wrong account password. The caregiver's home has "Stop seeing <name>'s reminders" with a
confirmation (not shown to the demo caregiver). Tests: [test_caregiver_self_service.py](backend/tests/test_caregiver_self_service.py),
[test_caregiver_self_service_pg.py](backend/tests/test_caregiver_self_service_pg.py),
[caregiver-self-service.test.tsx](frontend/__tests__/caregiver-self-service.test.tsx).

Not built: notifications to caregivers.

---

## Adherence patterns

FR-3.2.5. `GET /patients/{id}/trust-scores` (physician) now carries, next to each medication's trust score, its
adherence pattern (`archetype`: key, label, the rule that decided it and a suggested next step), shown on the patient
page's "Trust and adherence pattern" tab. Deterministic, from the trust score and its stored components only
(`adherence_archetype` in [services/trust_score.py](backend/app/services/trust_score.py)); the score is computed
exactly as before. Checked in order:

| Pattern | Rule |
|---|---|
| Unreliable Reporter | either signal: the trust score's own latency rule (a score from 0.6 to 0.85 with very even response times, which `classification` already calls `unreliable_reporter`), or reports of at least 85% of doses taken in 90 days (`historical_rate_90d`) while refills come on average 25% or more later than the supply lasts (`refill_ratio` at least 1.25) |
| Consistent Adherer | trust score 0.85 or above |
| Occasional Skipper | trust score from 0.6 up to 0.85 |
| Chronic Non-Adherer | trust score below 0.6 |

The bands are the same as the older `classification` field (unchanged), so the two agree: the pattern equals the
classification except that the refill rule can also name an Unreliable Reporter in a score band, because
`classification` does not read refills. The trust score has no clinical-outcome component (its module header lists
one, the computation does not), so refills are the only clinical cross-check; without refills in the last 180 days
the ratio is the neutral 1.0 and the refill rule does not fire.

The tab may be empty on the static synthetic demo data: the trust score reads the 90 days before today
(`CURRENT_DATE`), and that computation is unchanged, so a record whose doses all lie further in the past has no trust
score to name.

Trust score weights (FR-3.2.3, `WEIGHTS` in [services/trust_score.py](backend/app/services/trust_score.py)): 0.25 x the
90-day rate, 0.15 x the 60-day rate, 0.15 x the 30-day rate, 0.20 x the response pattern and 0.25 x the refill
alignment, minus the 0.15 yes-streak penalty, clipped to 0 to 1. The 60-day rate (`rate_60d`, now also in
`components`) took 0.15 of the 90-day rate's former 0.40, so a score moves by 0.15 x (60-day rate - 90-day rate):
not at all when the two rates are equal, at most 0.15. The 0.6 (low-trust Yes, FR-3.2.4) and 0.85 cut-offs are
unchanged, but a score near one can cross it. Measured on a local cohort from the generator (`ingest_synthea
--fallback --max-patients 300 --no-rearrange`: 300 patients, 613 patient-medication pairs with doses in the last 90
days), old against new weights: 2 pairs fall below 0.6 and 1 rises above it; 6 fall below 0.85 and 4 rise above
it; the largest change is 0.027 and the mean change is 0.000. The staging and production patients were not measured.
A stored score keeps the old weights until it is recomputed, which happens only when someone with
`view_trust_scores` opens the patient's trust scores (`GET /patients/{id}/trust-scores`, the record's "Trust and
adherence pattern" tab); the low-trust Yes check and the trust-score sort read the latest stored score, so until then
they mix scores under both weightings.

### Unverified dose answers

FR-3.2.4. A "Yes" from a patient whose trust score for that medication is below `TRUST_UNVERIFIED_THRESHOLD`
(default 0.6; a medication with no stored score counts as 0.5) is saved as reported but not taken: the
`adherence_events` row has `patient_response` YES and `taken` false, so every adherence rate counts it as not taken
(the missed-dose outreach rule too), and a `dose_verifications` row (new table) stores the flag
`unverified_low_confidence`, the trust score and the threshold. The trust score and the claim-reliability replay read
what the patient reported, so they still see it as a Yes claim (on every other row the claim equals `taken`). The answer to the patient is unchanged ("Recorded"); the response body says
`"taken": false` with the flag. Code: [services/reminders.py](backend/app/services/reminders.py),
[routers/dose_verifications.py](backend/app/routers/dose_verifications.py),
[data/models_adherence.py](backend/app/data/models_adherence.py).

- `GET /care-alerts/unverified-doses` and `GET /patients/{id}/unverified-doses` (`verify_doses`: physician and
  nurse, care team only): the answers with status pending (or `?status=confirmed|rejected|all`), each with its
  evidence (trust score and threshold). Shown on the Care-team alerts page as "Dose answers to review".
- `POST /patients/{id}/unverified-doses/{verification_id}/decision` with `{"decision": "confirm" | "reject", "note"}`:
  confirm sets the dose to taken, reject keeps it not taken; both set `clinician_verified` and store who and when.
  Once only (a second decision is a 409), an audit row `review_unverified_dose` each time. A restricted demo login
  gets 403.
- Not built: automated corroboration (a matching refill or a smart bottle) does not confirm an answer on its own yet.

### A "No" is strong evidence, a "Yes" is weak (off by default)

FR-3.2.3 and FR-3.2.4, behind `TRUST_YES_REQUIRES_BACKING` (default `false`, so live scores do not change until it is
set to `true`). Self-reported adherence is specific but not sensitive: a patient who says they missed a dose almost
always did, while a "Yes" tends to overstate adherence (Stirratt et al., NIH Adherence Network panel, Translational
Behavioral Medicine 2015, [doi:10.1007/s13142-015-0315-2](https://doi.org/10.1007/s13142-015-0315-2); in a 2024
meta-analysis of 65 HIV antiretroviral studies self-report ran 3.94% above indirect measures, 95% CI -4.48 to 13.44,
and most self-report tools above electronic monitoring, Liao et al.,
[doi:10.1186/s40249-024-01221-4](https://doi.org/10.1186/s40249-024-01221-4)). With the setting on:

- A "No" or a missed dose (any answer that is not a Yes) counts as not taken in the trust score's 30, 60 and 90-day
  rates at once and never creates a review; that was already so, and a test now holds it for both settings.
- A "Yes" counts as taken in those rates only when it is backed: the dose came from a pill box (`source`
  `smart_pillbox`), a refill of that medication covers the day (from `refill_date` to the day before `refill_date + supply_days`),
  or a clinician confirmed it in the review queue (this last source goes beyond the research item; a clinician's
  rejection counts as not taken, whatever backs it). A Yes with none of these is left out of the rates: it moves
  them neither way. A window with no counted dose keeps the 0.5 default. The components add `unbacked_yes_90d` and
  `yes_requires_backing`.
- A "Yes" from a patient with a trust score of 0.85 or above is no longer marked `clinician_verified` on the score
  alone. The low-trust Yes path above (not taken, pending review) is unchanged.
- Unchanged either way: latency, the yes-streak penalty, refill alignment, the weights and the 0.6 and 0.85 cut-offs.

Measured on the same local generator cohort as the 60-day rate above (`ingest_synthea --fallback --max-patients 300
--no-rearrange`: 300 patients, 613 patient-medication pairs with doses in the last 90 days), off against on: 347 pairs
of 222 patients change band, and the archetype changes with the band in every case (165 Consistent Adherer to
Occasional Skipper, 179 Occasional Skipper to Chronic Non-Adherer, 3 Consistent Adherer to Chronic Non-Adherer); no
pair moves up. The mean score change is -0.128 (largest -0.361). The bands go from 215 high, 349 middle, 49 low to 47,
335 and 231. On that data a pair has on average 24 unbacked Yes answers in 90 days, because the generator gives
only a quarter of the doses a pill box and draws refills for medications on their own, so most Yes answers have
no backing and the No answers dominate the rates. Staging and production were not measured.

Limits: the sources study questionnaires and recall, not one-tap reminder answers, so the asymmetry is likely but
not shown for this setting. With few backed answers the rates rest on few doses.

### Snooze and the reason for a No

FR-3.2.2. `POST /patients/{id}/respond` takes `response` YES, NO or SNOOZE (anything else is a 422) and, with NO
only, an optional `reason` (up to 500 characters), stored in `adherence_events.reason_if_no` (a nullable column
added at startup when missing) and shown with the dose in the record. SNOOZE writes no dose answer, so it is never
counted as missed: it stores a `dose_snoozes` row (new table) whose re-reminder is due 10 minutes later. The
reminder schedule shows the dose as `snoozed` with a `snooze_10min` reminder at that time, and a patient who opted
in to dose emails gets the dose email once more, on the first `/ops/notify` run from that time until 45 minutes
after it (so the email can come up to one scheduler interval late), unless the dose was answered that day or the
medication is no longer active. The `snooze_10min` time and the SNOOZE reply's `remind_at_time` are in
`NOTIFY_TIMEZONE`, the clock the dose times are read in (not the server's UTC), and the patient page shows that time
("We will remind you again in 10 minutes, at 8:05 AM."). `remind_at` stays an ISO time in UTC.

### Simulated wearables feed

NFR-4.2.1. `GET /patients/{id}/wearables?days=30` (or `days=90`; any other window is a 422) returns the patient's
daily steps, resting heart rate and sleep hours from `wearable_daily`, oldest first
([routers/wearables.py](backend/app/routers/wearables.py)). The window ends on the database's date (`CURRENT_DATE`),
the same clock as the trust score's windows, so the card and the trust score never disagree about which day is today
([test_wearables_db_date.py](backend/tests/test_wearables_db_date.py)). Every row today is written by the simulated clinic
(`app.sim.clinic`, about 40% of simulated patients own a wearable), so the response carries `label` "Simulated
wearable data", `simulated: true`, a `source` and `simulated` flag on every reading, and `sources` naming the device
source ("Simulated wearable feed (no real device is connected)"). A row with `source = 'recorded'` would be shown as
"Recorded device feed" and not called simulated. The response also has a summary (days with data and the mean of
each value).

Who sees it, the same people as vitals: physician and nurse on the patient's care team, the patient for their own
record, and the admin de-identified (by MRN only; the summary and the MRN, no daily rows, no dates, no
`patient_id`). Pharmacist, coordinator and any role not on the route's explicit list get 403, as does an off-team or
unknown patient. Each allowed read writes a `view_wearables` audit row with the window and the row count only.

The clinician patient page has a "Wearables (simulated)" tab for physician, nurse and admin: the card "Simulated
wearable data" with a Simulated badge, the device source, the summary, a 30 or 90 day switch and, for clinicians,
a table of daily readings (newest first) with a Simulated badge on every row
([components/clinical/Wearables.tsx](frontend/components/clinical/Wearables.tsx)). The wearables are not a model
feature.

Device signal in the trust score (FR-3.2.3), behind `TRUST_DEVICE_SIGNAL` (default `false`; leave it off). Off, no
device query runs and the trust score is computed exactly as before: tests/test_trust_device.py compares two fixed
cases with output computed on the previous main and checks on Postgres that wearable rows change nothing, and the
whole local cohort was compared once (below). On ([services/trust_device.py](backend/app/services/trust_device.py)):

- A Yes day is a day in the last 90 days with a Yes for that medication. A covered Yes day also has a wearable row;
  an active one has at least 1,000 steps.
- With at least 14 covered Yes days, the score gains 0.05 x (active Yes days / covered Yes days), after the
  yes-streak penalty, clipped to 1.0. Fewer covered days (no wearable included): no change.
- It never lowers a score: a still day is not evidence of a missed dose. The most it adds is 0.05, so it can only
  lift a score that is within 0.05 below a band edge (0.60, 0.85) across it.
- The components add `device_yes_days_covered`, `device_yes_days_active` and `device_bonus`.
- Yes days are the patient's claims, backed or not, also with `TRUST_YES_REQUIRES_BACKING` on (whose effect on the
  score is in the rates), so with both settings on the bonus is added to a score whose rates count backed Yes
  answers only.
- Assumptions: the feed is daily, so "near the dose time" can only mean "the same day", and movement on a dose day
  says the patient was up and about, not that the dose was taken. The constants were fixed before the cohort below
  was read; nothing was tuned on it.

Measured once locally (`python -I scripts/trust_device_experiment.py`, result in
[docs/metrics/trust-device-2026-12-04.json](docs/metrics/trust-device-2026-12-04.json)) on a seeded cohort: the
generator's 10,000 patients (`ingest_synthea` fallback, clock pinned to 2026-08-21) plus `app.sim.clinic catchup`
through 2026-12-03 (104 simulated days, 410,592 wearable rows for 3,948 patients). Held-out patients only: the test
slice of the live time split (the newest 2,000 patients), 3,985 patient-medication pairs with a dose in the last 90
days. Off against on: 316 pairs of 252 patients change band, all upwards (257 middle to high, 59 low to middle), and
316 pairs change archetype. 1,427 pairs of 736 patients get a bonus; the mean change is
+0.018 over all pairs and +0.049 over the pairs with a bonus (largest +0.05). The bands go from 883 high, 2,593 middle,
509 low to 1,140, 2,395 and 450. With the setting off, the trust scores of all 19,989 pairs in that database were
byte-identical to the previous main's (same JSON, compared once locally); no trust score row was written.

Reading: it does not help, so it stays off. Corroboration averages 0.986 among pairs with a bonus, because the
simulator draws steps without reference to doses and almost every day passes 1,000 steps: the bonus is in effect
"owns a wearable". In the simulated data a Yes always means the dose was taken, so there is no over-reporting for
the signal to catch, and the 59 pairs moved from low to middle would no longer have their Yes answers held for
review. A real test needs recorded device data and a measure of true adherence.

Out of scope: an ingest route for a real device feed. Nothing reads from a device or a vendor API today, every
`wearable_daily` row comes from the simulator, and the API has no write path for it. A real feed would need its own
consent, device pairing, vendor terms and `source = 'recorded'` rows; the read path and the `Recorded device feed`
label are ready for those rows.

---

## Care-team alerts

FR-3.3.4, in-app only: nothing is emailed or pushed, and an alert never schedules, approves or changes anything.
Rules in [services/care_alerts.py](backend/app/services/care_alerts.py), routes in
[routers/care_alerts.py](backend/app/routers/care_alerts.py), page `/care-alerts` ("Care-team alerts" in the nav).

| Event | Severity | Goes to |
|---|---|---|
| The patient's level drops to low from moderate or high | low | the coordinator on the care team |
| The level changes to moderate: any calibrated score above 0.4, or the er_visit_30d score at or above that model's own decision threshold (metrics.json; 0.061 on the live model) | moderate | the nurse on the care team |
| The level changes to high: any calibrated score above 0.7 (the requirement's "ER probability above 0.7") | high, marked immediate | the physician on the care team |
| 3 or more consecutive missed doses of a high-risk medication (furosemide, lisinopril, losartan, amlodipine, metformin: a demo list for clinical review), the latest within 7 days of the data's date anchor | outreach work item | the nurse on the care team |

Alerts are about changes: the first time the sweep sees a patient it only stores the level, and a run of missed
doses that already needs outreach is recorded as seen without an alert (`care_alert_seen`, with the patient in
`care_alert_baseline`), so the first run over the whole population raises nothing. After that each real level change
raises one alert, and each new run of misses that reaches outreach raises one item.

- `POST /ops/alerts/evaluate` (machine token) scores the live population the way `/ops/drift` does (newest
  `DRIFT_MAX_PATIENTS`, loaded models and thresholds) and stores new alerts; [notify.yml](.github/workflows/notify.yml)
  calls it after `/ops/notify` every 15 minutes, also when that step fails. Only patients with a care team are
  considered.
- Idempotent: the last level per patient is kept in `patient_alert_state`, so an unchanged level adds nothing, and
  each alert has a unique `dedupe_key` (the patient and its count of level changes; for outreach, the patient, the
  medication and the date the current run of misses started, read from the whole history, so a run growing from 3
  to 30 misses stays one item). A conditional update on the stored level lets one of two overlapping runs win. The
  date anchor is the day after the data's latest encounter, the same one the scores use.
- `GET /care-alerts`: physician, nurse and coordinator see open alerts routed to their role for patients on their
  own care team; the nurse and physician see the scores behind a risk alert and the medication of an outreach item,
  the coordinator sees the level change only. The admin sees every alert by MRN, with the level change and scores,
  never a name or a medication. Pharmacist and patient get 403.
- `POST /care-alerts/{id}/acknowledge` (`acknowledge_alerts`: physician, nurse, coordinator; never the admin, and
  never a shared demo login, which gets a 403 and no button) marks an alert seen, once, by the routed role on the
  care team, and stores who did; anything else is a 404.
- Audit: `view_care_alerts`, `acknowledge_care_alert`, and one `evaluate_care_alerts` row per run with the counts
  (patients per level, first sightings, level changes, alerts created by kind); refused `/care-alerts` requests go
  through the audit middleware like other patient-data paths.
- Limits: the sweep uses the training feature SQL (as drift does), so sign-up patients are not in it yet, and a
  patient the patient page would call "Not enough data yet" is scored on the training defaults. New tables only
  (`care_alerts`, `patient_alert_state`, `care_alert_baseline`, `care_alert_seen`).

---

## Nightly batch scores (NFR-4.4.2)

A batch run scores every live patient for every loaded target with the live model and stores the scores with the
model version. Job in [ml/batch_score.py](backend/app/ml/batch_score.py), tables in
[data/models_scores.py](backend/app/data/models_scores.py).

- Entry points: `python -m app.ml.batch_score` (loads the live bundle as the API does, runs once, prints the run
  as JSON) and `POST /ops/scores/run` (machine token, like the other `/ops/*` routes): 202 with the run id while
  the run goes on in a background thread of the API, 409 while a run is going in that process, 503 without models.
  `GET /ops/scores/run/{run_id}` returns that run's row. [batch-score.yml](.github/workflows/batch-score.yml) starts
  a run every night at 07:30 UTC with the same `OPS_TOKEN` secret and `API_BASE` variable as notify.yml, polls the
  run every 30 seconds and fails unless it ends `succeeded` within 25 minutes; it skips with a notice when the
  secret or the variable is missing.
- One scoring path: the scores come from the list risk sort's own function (`app.main._population_scores`:
  `drift.load_live` and the loaded models), with the sample cap (`DRIFT_MAX_PATIENTS`) lifted so every patient is
  scored. The risk sort itself still uses its cached sample.
- `score_runs` keeps one row per run: trigger (`cli` or `ops`), started and finished time, seconds, status
  (`running`, `succeeded`, `failed`), model version, patients and rows written, and on failure a fixed reason or
  the error's type (never patient data). `patient_scores` keeps the latest score per patient and target (score,
  the model's calibrated flag, model version, scored time, run id), so it stays at patients times targets rows
  instead of growing that much every night against the database volume limit.
- Fails loudly: no models, no live patients, a model swapped by a retrain during the run, or any error marks the
  run `failed` and the CLI exits 1 (the workflow fails on it too). When even the run row cannot be written (the
  database is down), the CLI exits 1 and the route answers 500, with no row. A run writes all its scores and marks
  itself succeeded in one transaction, so a failed run leaves the previous scores in place.
- Audit: one `batch_score` row per started route call (run id, status, model version). New tables only, created
  at `init_db`.
- The patient list reads these scores for its risk bands (FR-3.3.1, see the list paragraph under Privacy controls).
- Limits: it scores the patients the training feature SQL returns, as the alert sweep does, so sign-up patients
  are never scored (that SQL leaves them out: they are not model data). The route runs the job inside the API
  process, as retraining does, and holds every live patient's features in memory at once (the risk sort already
  holds up to `DRIFT_MAX_PATIENTS`); for a much larger cohort run the CLI on its own host. A run whose process
  stops mid-run (a deploy, say) keeps the status `running`. Old scores are never deleted: a patient the feature SQL
  no longer returns, or a target no longer served, keeps its last band, with its own model version and date.
- Measured locally (seeded 10,000-patient cohort, 3 targets, a laptop, own Postgres 16): about 2.8 seconds per
  run (`score_runs.seconds`, three CLI runs) and 6 seconds for the whole CLI command, against the 4-hour budget.

---

## Research seed: clinician reliance on the model

A small study feature, not part of the FRD. It records what a clinician looked at before deciding, so the team can
see whether opening the explanation changes how often the model's advice is followed. It changes no model,
threshold, model selection, promotion gate or demo account.

- Decision metadata. The three clinician decision routes, `POST /approvals/{rec_id}/decision`, the older
  `POST /schedule/{rec_id}/action` and `POST /patients/{id}/override`, accept two optional fields:
  `rationale_viewed` (true when the clinician opened the plain-words explanation for that patient before
  deciding) and `decision_seconds` (0 to 3600, seconds from first opening the patient's risk card or Approvals
  row to the decision; outside that range the request is refused with 422 and nothing is saved). Both go into
  the decision's audit row (`audit_log.details`), where these routes already keep the decision metadata (action,
  reason category), so there is no migration. A client that sends neither field works as before, and its audit row
  has neither key. Code: [services/reliance.py](backend/app/services/reliance.py).
- Study data only. Nothing is added to `hitl_actions`, the table the override-label path reads
  ([ml/feedback.py](backend/app/ml/feedback.py)), so these fields never reach retraining
  ([test_decision_reliance.py](backend/tests/test_decision_reliance.py) checks it).
- The frontend ([lib/reliance.ts](frontend/lib/reliance.ts)) starts a patient's clock when the override form on the
  risk card or the patient's Approvals row is first shown, marks the explanation as viewed when "Explain this score
  in plain words" is pressed, and sends both fields with the next decision on that patient. It keeps this per
  patient in the browser tab's sessionStorage, so an explanation opened on the patient page still counts for an
  approval made in the same tab; a saved decision clears it. Seconds above 3600 are left out instead of sent.
- Reliance panel. `GET /oversight/reliance` (admin, the same roles as `GET /oversight`; aggregates only, no
  patient, MRN or clinician) feeds a "Reliance on the model" card on the admin Oversight page
  ([ReliancePanel.tsx](frontend/components/admin/ReliancePanel.tsx)). It reads the latest 20,000 decision audit
  rows and shows, per group (explanation viewed, not viewed, not recorded for older clients): decisions, overrides,
  override rate and median decision seconds. An override is a rejected or modified recommendation or an overridden
  score; an approval follows the model.
- Right or wrong. For recommendation decisions (they carry the model's probability): the model said yes when the
  probability was at or above the target's live threshold (the predict path's rule). The outcome is an encounter
  of the target's type (ER for `er_visit_30d`; ER, inpatient or urgent care for `care_need_*`, the training
  labels' types) from the day the recommendation was made to that day plus 30 or 90 days, known only once that
  window has closed in the data (latest encounter date at or past its end). The model was right when the two
  match. The panel shows the follow rate (approvals over decisions) when the model was right and when it was
  wrong, and how many decisions have no known outcome yet. Score overrides are counted in the groups only.
- Any count under 10 shows "too few decisions" instead of a rate or median (`MIN_DECISIONS`). On the demo data the
  outcome is usually unknown: recommendations are made today, while the synthetic encounters end earlier.

### Research directions (reliance)

- Lane, Boussioux, Ayoubi, Chen, Lin, Spens, Wagh and Wang, "The Narrative AI Advantage? A Field Experiment on
  Generative AI-Augmented Evaluations of Early-Stage Innovations", Harvard Business School Working Paper 25-001
  (2024). Showed that evaluators followed an AI's recommendation more often when it came with a written rationale
  than as a bare verdict, on subjective criteria. We built: a record of whether the explanation was opened before
  each decision.
- Guo, Wu, Hartline and Hullman, "A Decision Theoretic Framework for Measuring AI Reliance", ACM FAccT 2024
  ([arXiv 2401.15356](https://arxiv.org/abs/2401.15356)). Showed that reliance should be measured against whether
  the AI was right, separating good reliance from over-reliance. We built: the panel's follow rate when the model
  was right versus when it was wrong.

---

## Two-factor sign-in (staff)

NFR-4.3.2. Real staff accounts (physician, nurse, coordinator, pharmacist and admin: `AUTH_USERS` logins and invited
staff) must turn on TOTP two-factor sign-in at `/account/two-factor` (linked in the nav for those accounts). Demo
accounts never use it: they keep signing in through the demo email form, unchanged, and the staff routes answer 403
for them. Patients do not use it. Code: [services/mfa.py](backend/app/services/mfa.py),
[routers/mfa.py](backend/app/routers/mfa.py), [data/models_mfa.py](backend/app/data/models_mfa.py).

1. Enrol: `POST /auth/mfa/enroll/start {password}` asks for the current password again (a wrong one counts toward
   the same per-username failure limit as `/auth/login`: 5 in 5 minutes block both), then returns a new secret as
   text and as an `otpauth://` link for an authenticator app, and an `enrolment_id`. The page draws a QR code of
   that link in the browser ([components/QrCode.tsx](frontend/components/QrCode.tsx), the MIT `qrcode` package,
   pinned; the secret is never sent to another service), with the setup key and an "Open in authenticator app"
   link below it. `POST /auth/mfa/enroll/confirm {enrolment_id, code}` checks one code against the latest start
   only; then two-factor is on, the answer carries 10 one-time recovery codes, shown once, and a new session token:
   the account's session version goes up, so every older session of that account ends.
2. Sign in: `/auth/login` with the right password answers `{"mfa_required": true, "mfa_token": ...}` for an
   enrolled account instead of a session token. The `mfa_token` is a 5-minute JWT with `typ: "mfa"` that every route
   refuses as a session, and it works once (its `jti` is stored when used). `/sign-in/code` sends it with a 6-digit
   code or a recovery code to `POST /auth/mfa/verify`, which answers exactly as `/auth/login` does. If the enrolment
   cannot be read, the sign-in answers 503: an enrolled account is never let in on its password alone.
3. Turn off: `POST /auth/mfa/disable {password, code}` needs the password and a valid code (or a recovery code); the
   session version goes up and the answer carries a new token.
4. Admin reset: `POST /auth/mfa/reset {username, password}`, a configured `AUTH_USERS` admin only (the demo admin
   and every other role get 403), with the admin's own password again (counted like enrolment's). It turns that
   account's two-factor off, clears its attempts and lockout, ends its sessions and marks it for set-up: its next
   sign-in answers `mfa_enrolment_required` and the sign-in page opens `/account/two-factor`. Account management
   only: it shows no patient data. Audited as `mfa_admin_reset`, and the audit view shows whose (`target`).
5. `GET /auth/mfa/status` says whether two-factor applies to the caller and is on; staff roles also see whether the
   key is set.

Required, not opt-in: a real staff account that has not enrolled gets `mfa_enrolment_required: true` from
`/auth/login` (the sign-in page then opens `/account/two-factor`) and `403` with `detail` "Set up two-factor sign-in
before using staff pages." (`MFA_SETUP_REQUIRED` in [services/auth.py](backend/app/services/auth.py)) on every
route except `GET /auth/me` and the `/auth/mfa` routes it needs to set two-factor up (status, enrol start and
confirm, disable; `require_role(..., mfa_setup=True)`). Admin reset is not among them: an admin must have two-factor
on to remove someone else's. The check runs on every request, with the same lookup as the session version, so a session from
before enrolment was required is refused too, and so is an account after it turns two-factor off or an admin resets
it, until it enrols again. Any page that gets that 403 goes to `/account/two-factor` ([lib/api.ts](frontend/lib/api.ts)).
Demo accounts and the demo email gate are unchanged and never asked; patients are unchanged. Set `MFA_ENCRYPTION_KEY`
before deploying this: without it enrolment answers 503, so real staff could open only the setup page; the API logs
an error at startup in that case (when a non-demo staff login is configured, or in production). Tests:
[test_mfa_required.py](backend/tests/test_mfa_required.py) and
[mfa-required.test.tsx](frontend/__tests__/mfa-required.test.tsx).

| Rule | How |
|---|---|
| Secret at rest | Fernet (AES-128-CBC with HMAC-SHA256) under `MFA_ENCRYPTION_KEY`, in `staff_mfa.secret_enc`; never stored in the clear |
| No key | Enrolment answers 503 and stores nothing; a TOTP code cannot be checked, so an enrolled account gets in only with a recovery code (hashed, needs no key), never on its password alone |
| Codes | 6 digits, 30-second steps, one step of drift either way (pyotp); each step is accepted once (`last_step`), so a code cannot be replayed |
| Recovery codes | 10 codes of 80 random bits, stored as sha256 digests in `staff_mfa_recovery_codes`; a conditional update spends each once |
| Sessions | A session token carries the account's two-factor session version (`mv`); enrolment, disable and an admin reset move it on, and every request by a real staff account checks it, so older sessions end |
| Attempt limit | Counted in the database (`staff_mfa_attempts`, so a deploy does not reset it) before the code is checked, by one atomic update, so concurrent guesses cannot get past it: 5 attempts per account per 5 minutes, then 429. 20 failures in 24 hours lock that account's code step for 24 hours or until an admin reset (audited as `mfa_locked`). On top, 10/minute per address on verify and 5/minute per account on enrolment and disable |
| Audit | `mfa_enrol_start`, `mfa_enrol`, `mfa_disable`, `mfa_admin_reset`, `mfa_verify_ok`, `mfa_verify_fail` (`details.outcome`: `wrong_code`, `wrong_password`, `rate_limited`, `locked`, `key_missing`, `challenge_used`, `code_used`), `mfa_recovery_used` and `mfa_locked`; never a code or a secret |

Set `MFA_ENCRYPTION_KEY` on the API service (generate one with
`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`). Changing it makes
every stored secret unreadable, so enrolled staff can sign in only with a recovery code until an admin resets them;
keep it with the other secrets. The four tables are new (created at startup); no existing table changes.

---

## Rate limits

Every route except `/health` has a per-minute limit, set in one place:
[services/rate_limit.py](backend/app/services/rate_limit.py) (slowapi). Past it the route answers 429 with
`{"status": "rate_limited", "message": "Too many requests. Try again later."}` and `Retry-After`; the body never
names the limit. Anonymous routes count per client address. Signed-in routes count per account (the verified JWT
subject, or the ops token), so staff behind one clinic address do not share a budget; the limit is checked after
the route's auth, so a bad token gets its 401 without using anyone's budget.

| Routes | Limit | Counted per | Why |
|---|---|---|---|
| `GET /health` | none | | Platform health checks call it; it reads nothing |
| `POST /auth/login` | 10/minute | address | Password guessing. On top, 5 failed sign-ins per username in 5 minutes, from any address, refuse that name until the oldest ages out (any name, known or not; not demo logins, whose passwords are public; in-process) |
| `POST /auth/demo-login` | 10/minute | address | One-click demo sign-in (stores nothing). When an email is sent too, 20 per email per hour, from any address, in the same limiter storage |
| `POST /auth/mfa/verify` | 10/minute | address | Checks a second-factor code. On top, 5 attempts per account per 5 minutes and a 24-hour lock after 20 failures, counted in the database |
| `POST /auth/mfa/enroll/start`, `POST /auth/mfa/enroll/confirm`, `POST /auth/mfa/disable` | 5/minute | account | Check a password or a code; confirm and disable share the database attempt limit above |
| `POST /auth/mfa/reset` | 20/minute | admin | An admin resetting staff accounts one by one |
| `POST /onboarding/start`, `POST /auth/password-reset/request` | 5/minute | address | Each can send an email. The services also allow 3 per email per 15 minutes and 10 per address per hour. The 429 here depends only on the caller's address, so it says nothing about whether an email has an account |
| `POST /onboarding/verify`, `POST /onboarding/complete`, `POST /auth/password-reset/confirm`, `POST /staff/invites/accept` | 5/minute | address | Check a token or set a password, so they are what a guesser would hit |
| `POST /notifications/unsubscribe` | 20/minute | address | A one-click write from a signed link; the signature is the guard, the limit only caps volume |
| `POST /staff/invites` | 5/minute | admin | Sends an email; the service also allows 20 per admin per hour |
| `POST /ops/notify` | 5/minute | ops token | Sends the due reminder emails; notify.yml calls it every 15 minutes |
| `GET /auth/me`, `GET /auth/mfa/status`, `/models/metrics`, `/hipaa/data-flow`, `/approvals/queue`, `/oversight`, `/schedule/care-team`, `GET /notifications/preferences`, `GET /staff/invites`, `GET /admin/demo-leads` | 60/minute | account | Reads behind page loads and refreshes; the same as `RATE_LIMIT_PER_MINUTE` |
| `POST /approvals/{id}/decision`, `/approvals/flags/{id}/resolve`, `/oversight/{id}/flag`, `/patients/{id}/refill-flags`, `/schedule/{id}/visit-date`, `/prescriptions/classify`, `PUT /notifications/preferences`, `POST /staff/invites/{id}/revoke` | 20/minute | account | One person working record by record stays well below; a script changing records in bulk does not |
| Patient, prediction, schedule, `/stats`, `/audit` and `/pharmacy/inventory` routes in `main.py` | 20, 30 or `RATE_LIMIT_PER_MINUTE` (60)/minute | account | Values unchanged; they used to count per address |
| `GET /ops/drift` 10, `POST /ops/retrain` 5, `GET /ops/retrain` 30 per minute | as listed | ops token | Values unchanged |
| `GET /care-alerts` 60, `POST /care-alerts/{id}/acknowledge` 20, `POST /ops/alerts/evaluate` 5 per minute | as listed | account, or ops token | A page read, a one-click write, and the 15-minute sweep |

[tests/test_rate_limits.py](backend/tests/test_rate_limits.py) sends each route one request past its budget, and
fails if a route is added without a limit.

| Setting | Default | What it does |
|---|---|---|
| `RATE_LIMIT_STORAGE_URI` | `memory://` | Where the counts live. `memory://` is per process, and a restart clears it. A Redis URI (`redis://host:6379/0`; also `memcached://` or `mongodb://`) shares the counts across processes and restarts; install that client package first, none is in requirements.txt. The `limits` package has no Postgres storage, so a `postgresql://` URI is refused at startup rather than ignored. |
| `RATELIMIT_ENABLED` | unset (on) | Read by slowapi itself, from the environment or `.env`: `false` turns every limit off. Only for measuring raw capacity in a load test ([docs/load](docs/load/load-stress-2026-11-28.md)); never set it in production. |
| `RATE_LIMIT_TRUSTED_PROXIES` | `0` | How many proxies in front of the app append to `X-Forwarded-For`. At 0 the header is ignored and the peer address is used, so a client cannot pick its own address. At N the Nth entry from the right is used (the one the outermost trusted proxy wrote); entries to its left are the client's own claims and are ignored. |

Behind a proxy with the default of 0, every anonymous caller has the proxy's address and shares one budget. On a
host like Railway, check that its edge appends the client address to `X-Forwarded-For`, then set
`RATE_LIMIT_TRUSTED_PROXIES=1`. Leave uvicorn's `FORWARDED_ALLOW_IPS` unset (it trusts only 127.0.0.1): with `*`,
uvicorn replaces the peer with the header's first entry, which the client writes.

---

## Run locally

```bash
# Postgres 16 (Docker or Homebrew), then:
cd backend
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt                        # macOS: LightGBM also needs libomp (brew install libomp)
cp .env.example .env                                   # DATABASE_URL, DATABASE_URL_SYNC, JWT_SECRET
python -m app.data.ingest_synthea --fallback --max-patients 600
python -m app.ml.train
python -m app.data.assign_care_teams                   # MRNs, care teams, demo patient logins (idempotent)
uvicorn app.main:app --reload --port 8000

cd ../frontend && npm ci && npm run dev                # http://localhost:3000
python -m pytest -q                                    # from backend/
```

Demo logins are on outside production: `admin`, `physician`, `dr.patel`, `nurse`,
`rn.williams`, `coordinator`, `pharmacist`, `ph.chen`, `patient1`, `patient2`, `patient3`. In production they are off
unless `DEMO_LOGINS=true`. There is no email gate (owner decision 2026-12-17): each demo button on the sign-in page
signs in with one click, and the public link `/demo` (https://predictive-care.vercel.app/demo) opens the app as the
demo physician with no click at all (`/demo?as=nurse` picks another demo account). Both call
`POST /auth/demo-login {username}`, which accepts demo names only, stores nothing and returns the same token
`/auth/login` would. While a demo account is signed in, every page shows a banner: "Demo with synthetic data. The
production version sits behind sign-in with two-factor; no real patient data is here." While demo logins are on,
`/auth/login` refuses demo names with a 403 that points to the demo buttons; real accounts (`AUTH_USERS`, invited
staff, sign-up patients) sign in there as before. The endpoint still accepts an optional email with consent and then
records it; the admin page's "Demo sign-ins" tab lists those (`GET /admin/demo-leads`; the public demo admin sees
them masked) until the 90-day retention removes them. What is kept and for how long:
[docs/security/demo-email-gate.md](docs/security/demo-email-gate.md). They use synthetic data and act with their full role (`DEMO_FULL_ROLE` lists them all;
the admin's full role has no approve or override). `DEMO_READ_ONLY=true` makes every demo account view-only. After
loading data, run `python -m app.data.assign_care_teams` once so caregivers have care teams and the patient logins
have records. Real accounts go in `AUTH_USERS` as bcrypt hashes, and real staff see patients once a `care_team` row
names them:

```bash
python -c "from passlib.context import CryptContext; print(CryptContext(schemes=['bcrypt']).hash('your-password'))"
# AUTH_USERS={"dr.kim": {"password_hash": "$2b$12$...", "role": "physician", "name": "Dr. Kim"}}
```

## Monitoring

`GET /ops/drift` compares today's population with the training baseline. Training writes the baseline into
`metrics.json` (`drift_baseline`): decile bin edges and shares for every model feature and for each target's
predicted score, both taken from the same population the live check scores, built the same way. The endpoint
rebuilds the features with the training SQL, anchored on the day after the data's latest encounter like serving
(newest `DRIFT_MAX_PATIENTS`, default 20,000), scores them with the loaded models, and returns:

- `features` and `scores`: PSI per item, `PSI = sum((live - base) * ln(live / base))` over the same bins, each with a
  status: `ok` under 0.1, `watch` 0.1 to 0.25, `drift` above 0.25. `top` lists the five largest.
- `ks` per numeric item (NFR-4.1.4): a two-sample Kolmogorov-Smirnov test next to PSI, on every feature that is not
  a 0/1 column and on every score. The baseline keeps decile histograms, not raw values, so the statistic `D` is read
  at the baseline's bin edges, where both cumulative shares are exact; that can only understate the full statistic,
  so the test errs toward not flagging. Flagged `drift` when p < 0.01 and D >= 0.1 (the size floor stops a large
  sample from flagging a shift too small to matter). The top-level `ks` lists the flagged items. A KS flag opens the
  drift issue for review; it never starts a retrain.
- `auc_check` (NFR-4.1.4): live ROC-AUC on outcomes the loaded model never saw (features before its data end
  `as_of`, outcomes in the 30 or 90 days after it) against its test ROC-AUC in metrics.json, per target. It is `drop`
  only when the drop is more than 0.03 and a bootstrap 95% interval of live minus test AUC (200 resamples of the
  labelled patients, seeded; `live_minus_test_95ci`) lies entirely below 0. Until the label window has closed in the
  data and there are at least 200 labelled patients with 50 positives and 50 negatives, a target is
  `not_enough_labels` with `n_labelled`, `n_positive` and `n_negative`, and no AUC. An AUC drop opens the drift
  issue; it never starts a retrain. On an unchanged demo database the data ends at the model's `as_of`, so every target
  reads `not_enough_labels` with 0 labelled; the simulated clinic below closes the windows. A model not trained on
  the database reports `unknown`.
- `cbpe` (NFR-4.1.4): a label-free estimate per target from the same live scores, needing no outcomes, so it speaks
  30 or 90 days before `auc_check` can. Confidence-based performance estimation (Kivimaki, Bialek, Kuberski and
  Nurminen, [arXiv:2505.05295](https://arxiv.org/abs/2505.05295), accepted to Machine Learning; method and stated
  assumptions in the [NannyML docs](https://nannyml.readthedocs.io/en/stable/how_it_works/performance_estimation.html)):
  if the scores are calibrated, a patient scored p is a positive with probability p, so the expected confusion matrix
  at the live threshold gives `estimated_f1`, and the expected share of correctly ordered (positive, negative) pairs
  gives `estimated_auc` (own code in [ml/drift.py](backend/app/ml/drift.py), `cbpe_check`). A target is
  `possible_quality_drop` when either estimate is more than 0.03 below its test value (`test_f1`, `test_auc`), and
  `unknown` for an uncalibrated score. It is listed only: it is not in `flags`, opens no issue and starts no retrain,
  and `auc_check` on real outcomes stays the final word. Limits, as the sources state them: it cannot see concept
  drift (the link between features and outcome changing, for example a new treatment), it is only as good as the
  calibration, and it is unreliable for inputs outside the training range. On the in-memory sanity cohort
  (`--source memory --n 20000`), estimated on the test slice's own scores, it reads 0.021 to 0.022 above the real
  test ROC-AUC and 0.009 to 0.022 above the real test F1, so there it reads high, by about two thirds of the 0.03 margin. A
  bias that way hides drops rather than inventing them: the real AUC would have to fall about 0.05 below the test
  value before the estimate crosses the margin. So when the loaded model has a `cbpe_reference` (the estimate on its
  own test slice, stored at training), each estimate is compared with that stored estimate instead, which cancels the
  bias; `compared_with` says `stored_estimate` or `test_value` per metric, and `reference_f1`, `reference_auc` and
  `reference_threshold` show what was read. A metric falls back to the test value when the reference has no estimate
  for it, when the reference's realized test value differs from the model's (it does not describe this model), and,
  for F1, when it was taken at another threshold. A model trained before the reference was stored (the live one)
  gets exactly the comparison above. Tests: `backend/tests/test_cbpe_reference_live.py`. A target whose calibration did not lower test ECE
  (`calibrated_metrics_valid` false) gets `unknown`, as does one whose live scores give no estimate. The monitor job summary shows the table.
- `status`: the worst PSI band, as before (`unknown` with a `reason` when the loaded metrics have no baseline;
  retrain once to add it). `flags` names which of `psi` (PSI drift), `ks` and `auc_drop` fired, and `alert` is true
  when any did.
- `overrides`: clinician overrides from `hitl_actions` (total, last 30 days) and how often the recorded model score
  and the clinician's score sit on the same side of the model's threshold, per target.
- `model_version`, `n_live`, `generated_at`. Each call writes an audit-log row (`view_drift`).
- `simulation`: the simulated clinic's ledger (`origin`, first and last simulated day, drift settings, rows per
  table), `null` when it never ran. The monitor job summary names the simulated days.
- `storage`: an estimate of the Postgres volume in use. `database_mb` is `pg_database_size`, `wal_mb` the sum of
  `pg_ls_waldir()` (`null` with a `wal_reason` when the role may not call it), `estimated_used_mb` their sum,
  `limit_mb` from `DB_VOLUME_LIMIT_MB` (default 5000), `percent`, and `status`: `ok` under 80%, `watch` 80% to 90%,
  `alert` at 90% or above. It leaves out the other files Postgres keeps on the volume, so it reads below the real
  usage; the Railway volume page is the authoritative number. If the size query fails, `storage` is `null` with a
  `storage_reason` and the drift report is returned as usual.

[monitor.yml](.github/workflows/monitor.yml) calls it nightly (and by hand), writes the PSI and KS table, the flags
and the AUC check to the job summary, and opens or updates the one open issue labelled `drift` when `alert` is true
(a PSI drift, a KS flag or an AUC drop). Only PSI drift (`status` drift) then runs the retrain workflow.
Every run also writes the storage numbers to the job summary; at `alert` it opens or updates the one open issue
labelled `storage` ("Database volume above 90%"). A storage alert never starts a retrain.

Simulated clinic: `python -m app.sim.clinic catchup` (once) and `python -m app.sim.clinic daily` (a Railway cron
service, 05:40 UTC, described in [docs/ops/clinic-sim.md](docs/ops/clinic-sim.md); not created yet) keep the data
moving, so PSI, KS and the AUC check measure change that happened after the model's data end. Locally, after a
catch-up from 2026-08-21 to 2026-12-02 on 5,000 patients: `adherence_trend` PSI 0.48 (drift) and
`adherence_rate_90d` 0.24 with KS flags on both, the AUC check computed on 5,000 labelled patients per target, and
the Railway monitor job started a drift retrain that verified and swapped. With drift turned off every PSI stays
below 0.014.

## Retraining

`POST /ops/retrain` runs the same pipeline as `python -m app.ml.train` in a background thread and answers 202 with a
`run_id`; a second request while one runs gets 409. When training finishes, the new artifact is loaded back through
the hash check, and its hash must equal the one training computed. Only then are the served models swapped in place
(no restart, `/health` shows the new `model_version`). If anything fails, the previous `current.json` and
`metrics.json` are put back, so a restart still loads the old model. `GET /ops/retrain` returns the last run
(`state`, `previous_version`, `new_version`, `verified`, `swapped`, `error`); it is also kept in
`retrain-status.json` on the volume, and a run cut off by a restart reads as failed. It also keeps the last 10
finished runs (`history`: run id, trigger, outcome `promoted`, `kept_out`, `pinned` or `failed`, and the gate's
reasons for a kept-out run) and `gate_rejections`: how many runs in a row the promotion gate kept out. From 3 in a
row it is `repeated` with a plain `message`; `GET /ops/drift` carries the same as `retrain_gate`, and the monitor
and retrain workflows' job summaries print it (a notice only: it opens no issue and starts no retrain). With
`MODEL_VERSION` pinned the new model is verified but not swapped. One run per process: keep the API at one worker (the Dockerfile runs one).

FR-3.4.2 and FR-3.4.3 on the page: each risk card on the clinician patient page has "Rate this score" (correct,
partially correct or incorrect, optional reason, `POST /patients/{id}/feedback`) and "Override this score" (an
estimate from 0 to 100 percent sent as 0 to 1, a reason of at least 5 characters, `POST /patients/{id}/override`),
shown only to a role with `override_predictions` (physicians; not nurses, admins or a read-only demo). Missing or
invalid input and the API's 422 detail show in the form; the saved rating or override shows after the save. The model
score itself does not change. Screen readers hear each card and its rating control with the target's name ("Rate this
score: ER visit within 30 days"), so cards on one page never share a name.

Quarterly bias audit (NFR-4.1.5): `GET /ops/bias-audit` (machine token, like `/ops/drift`;
[routers/bias_audit_ops.py](backend/app/routers/bias_audit_ops.py)) runs the same `bias_audit` on the live labelled
patients the AUC check uses (features from before the served model's data end, outcomes in the windows after it;
[ml/live_bias_audit.py](backend/app/ml/live_bias_audit.py)), scored by the served models at their own thresholds. A
target whose outcome window has not closed is listed as `not_enough_labels`; a model not trained on the database is
`unknown`. [bias-audit.yml](.github/workflows/bias-audit.yml) calls it at 07:41 UTC on the first day of January,
April, July and October (and on demand); an AUC gap above 0.05 between two stable groups sets `review_needed`, adds a
warning and opens or updates the one open issue labelled `bias-review`. Reporting only: no model, threshold or gate
changes and no retrain. Needs the same `OPS_TOKEN` secret and `API_BASE` variable as notify.yml.

FR-3.4.3 ratings in monitoring: each rating also stores the served model version (`hitl_actions.model_version`, a
nullable column added at startup; older ratings count as "unknown"). `GET /ops/drift` has a `ratings` section
([ml/ratings.py](backend/app/ml/ratings.py)) with, per target and model version, the count and share of correct,
partially correct and incorrect ratings, and the monitor job summary shows it as a table. It is listed only: it is not a
drift flag, opens no issue and starts no retrain, and training does not read ratings.

FR-3.3.1 next visits on the page: the Overview tab of the clinician patient page (physician and nurse) has a "Next
visits" list built from the `upcoming_visits` that `GET /patients/{id}` already sends to roles that see visits, earliest
first: Scheduled (a booked date, or a visit the patient entered at sign-up), Recommended, not booked yet (approved or
modified by a clinician) and Pending clinician approval, each at its booked date or the start of its window. A booked
date before today is a past visit and is left out; a recommended or pending window stays even after it has passed. It
is read only and books nothing. The API is unchanged, so the caregiver summary and every other role's view are unchanged.

PC-F6, clinician overrides ([ml/feedback.py](backend/app/ml/feedback.py)). Each training run scores the patients
behind the overrides with the new model and records the agreement in `metrics.json` (`override_feedback`, with the
rule and the count). Below 200 overrides (`MIN_OVERRIDES_FOR_LABELS`) that is all they do: training reads none of
them and behaves as before. From 200 on, an override is a label only where no outcome exists yet, because it is a
clinician's judgment, not an outcome:

- One case per patient and target, the clinician's latest override. Its anchor is the override's date, or the
  serving anchor (the day after the data's latest encounter) when the data ends earlier.
- When that target's label window after the anchor has closed in the data, the observed outcome is the label at full
  weight and the override is not used. Otherwise the clinician's score is a soft label at weight 0.5: the row
  (features from before the anchor) enters as label 1 with weight 0.5 x score and as label 0 with weight
  0.5 x (1 - score).
- The rows join the train slice only, and only for patients outside the calibration and test slices. Model
  selection, calibration, the threshold and every reported metric stay on observed outcomes. `metrics.json` gets
  `override_labels` (counts per target, outcome rows, cases left out because they are held out) and
  `targets.<target>.override_labels`. With `--as-of` (a backtest) the cut-off sets the serving anchor and which
  windows have closed, and overrides recorded after it are left out.
- If labels are due (200 or more overrides) but cannot be built, the retrain fails with the reason
  (`OverrideLabelError`, shown as `error` in `GET /ops/retrain`) instead of training without them; the current model
  stays.
- Promotion gate ([ml/retrain.py](backend/app/ml/retrain.py) `promotion_gate`), on every retrain once a current
  model exists (owner decision, 2026-12-02), with or without overrides: the new model replaces the current one only
  if, on its held-out test slice (observed outcomes), every target trained with override labels has a higher ROC-AUC
  than the current model's, no other target's is lower, and no pair of groups in the bias audit has an AUC gap more
  than 0.01 wider than the current model's (AUCs and gaps compared unrounded; groups below 20 positives or 20
  negatives are listed in `groups_too_small`, not compared). `PROMOTION_BIAS_RULE=max_gap_interval` swaps that pair
  check for a softer one under test (largest gap per dimension, blocked when its paired 95% bootstrap interval
  of the widening is wholly above 0.01 or when the widening itself is above `PROMOTION_BIAS_POINT_CAP`, default
  0.03; groups with fewer than `PROMOTION_BIAS_MIN_POSITIVES` test positives, default 30, are left out and listed in
  `too_small_to_judge`, and a dimension with no group, or only one group, at or above that minimum that it can
  compare (20 negatives too) is listed in `not_judged` and `pair_fallback` and checked with the pair rule instead; `not_judged` also
  names a dimension where even the pair rule has no stable pair); unset or any other value
  keeps the pair check, which reads neither setting and gives the same output as before, see
  [horizons-and-gate-2026-12-03.md](docs/metrics/horizons-and-gate-2026-12-03.md). Which rule runs where: the code
  default is `pair`, and since 2026-12-05 staging and production set `PROMOTION_BIAS_RULE=max_gap_interval`, with
  the point cap (0.03) and the minimum (30 test positives) at their defaults and the one-group fallback of PR #143,
  so their retrains are judged by the soft rule. Agreement with overrides plays no part. `promotion` in
  `metrics.json` notes that the decision read the test slice, so a promoted model's test numbers are no longer an
  untouched estimate. Otherwise the candidate is written
  only under its version (`current.json` and `metrics.json` are never written for it), nothing is swapped, and `GET /ops/retrain`
  says why in `note` and `promotion`. The hash check and the `MODEL_VERSION` pin still apply. Only a first model,
  with no current one, is promoted without the comparison; when `current.json` names a model that cannot be loaded
  (missing file, hash mismatch), the retrain trains without the gate so it can recover, and records why in
  `promotion.gate_skipped` (`metrics.json` and `GET /ops/retrain`).

Gate blind spots (2026-12-05, written while staging and production still ran `pair`; nothing promoted): the soft rule's fallback now also
covers a dimension with exactly one group at `PROMOTION_BIAS_MIN_POSITIVES`, where it had no gap to compare and so
judged nothing (ER gender in PR #142: 34 and 24 test positives); the pair rule judges that dimension instead. On a
30,000-patient cohort from the same generator (same split) the bias check judges 25 of 28 dimension-target pairs, ER
included; `pair` still promotes no candidate, and the soft rule promotes 12 of 13 on the live targets and none on the
7 and 14-day targets. Details and numbers:
[docs/metrics/gate-blind-spots-2026-12-05.md](docs/metrics/gate-blind-spots-2026-12-05.md).

[scripts/sim_overrides.py](scripts/sim_overrides.py) adds simulated clinician overrides for local and staging demos
(never production; it refuses unless `ENVIRONMENT` is development, test, local or staging, and unless the database
host equals the required `--target-host` and is localhost, 127.0.0.1 or ::1; any other host is refused unless you
name it with both `--target-host` and `--staging-host`, and a host containing "production" or matching the
production Railway host pattern is refused even then). Each simulated clinician
sees a noisy version of the patient's planted true risk and overrides where it disagrees with the model; rows are
marked `sim-clinician-NN` with a `[simulated]` reason, insert only, and a repeated run adds nothing.

[retrain.yml](.github/workflows/retrain.yml) runs weekly (and by hand, and from the monitor on drift): it starts a
run, polls until it ends, and fails the job if the run failed or the new model did not verify.

Both `/ops` routes take a machine token, never a user JWT: `Authorization: Bearer $OPS_TOKEN`, compared in constant
time. Without `OPS_TOKEN` they return 503. Generate one with `openssl rand -hex 32`.

## Notifications

Patient emails go through the same sender as onboarding (`EMAIL_PROVIDER` = `console`, `brevo`, `smtp` or `ses`; on
Railway use `brevo`, which sends over HTTPS, see [Patient email sign-up](#patient-email-sign-up)).

- Password reset: `POST /auth/password-reset/request {email}` always answers 202 with the same body; a single-use
  link valid 30 minutes goes to accounts that have a password. `POST /auth/password-reset/confirm {token,
  new_password}` takes 12 to 72 bytes and stores a bcrypt hash. Pages: `/reset-password`, `/reset-password/confirm`.
  Invited staff (staff_accounts), patient sign-up accounts and caregiver accounts (caregiver_accounts) all reset here
  with the same answers; a reset writes only to the kind of account it was issued for. Demo logins are never resettable. A reset increments the
  account's `token_version`, and tokens issued before it get 401 from then on.
- Predictions: a patient is scored when they have data in the model's feature window (at least one adherence
  event or encounter before the serving anchor, and not every measured input missing; `app/ml/sufficiency.py`).
  Only a patient who fails that gets `{"status": "insufficient_data", "reason": ...}` ("Not enough data yet").
  Sign-up patients are scored once they have data; they stay out of training, drift baselines, the
  recommendation seed and the planted-signal rearrangement.
- Visit reminders: one email 24 hours before an approved visit (the coordinator's scheduled date when set, else the
  window start; 09:00 in `NOTIFY_TIMEZONE`). Visit type and dates only. On by default.
- Dose reminders: medication name and dose at `reminder_time_1` / `reminder_time_2`, once per dose per day, within
  45 minutes of the time. Off until the patient turns them on at `/notifications`.
- Dose reminder tiers (FR-3.2.1, `NOTIFY_DOSE_TIERS=true`, off by default): one email 15 minutes before the dose time
  (sent from T-15 until T-5), one 5 minutes before (T-5 until T), the dose-time email above, and a missed-dose email
  10 minutes after (T+10 until 45 minutes later) only while the dose has no Yes or No that day. The before-dose tiers
  stop once the dose is answered. Each tier is claimed once in `notification_log` (`ref_id`
  `<medication>:<slot>:w15`, `:w5`, `:missed`; the dose-time claim keeps its old key), and a run sends only the
  tiers whose own window it falls in, so a late run skips a tier instead of sending several at once. With the
  15-minute schedule below some tiers are skipped; the true 15 and 5 minute timing needs `/ops/notify` every 5
  minutes. Turning both on is an owner decision: a dose can then take four emails against `NOTIFY_DAILY_CAP` (250 a
  day), and no cron schedule was changed here. Email only: the push, SMS and care-team copies of the requirement are
  not built (care-team alerts for repeated misses come from the alert sweep, see [Care-team alerts](#care-team-alerts)).
- Only verified addresses get mail; reserved and demo domains (`example.com`, `example.org`, `example.net`, `*.test`,
  `*.invalid`, `*.example`, `*.localhost`, `*.local`) never do. Every reminder has a signed unsubscribe link.
- [notify.yml](.github/workflows/notify.yml) calls `POST /ops/notify` (machine token) every 15 minutes. Each send is
  recorded in `notification_log` (unique on kind, ref_id, window_key), so repeated or overlapping runs send once.

| Variable | Default | Meaning |
|---|---|---|
| `NOTIFY_DAILY_CAP` | `250` | Reminder emails per UTC day; the run stops cleanly at the cap. Brevo's free plan allows 300 emails a day, so 250 leaves room for sign-up and reset mail, which is not counted here. |
| `NOTIFY_TIMEZONE` | `UTC` | IANA zone for reminder times and the 09:00 visit time |
| `NOTIFY_DOSE_TIERS` | off | `true` adds the 15 and 5 minute reminders and the missed-dose email (FR-3.2.1) |
| `NOTIFY_APP_URL` | `http://localhost:3000` | Frontend base for the portal and unsubscribe links |
| `NOTIFY_SIGNING_KEY` | `JWT_SECRET` | Secret for unsubscribe links (a derived key either way) |
| `PASSWORD_RESET_URL` | `http://localhost:3000/reset-password/confirm` | Link base in reset emails |

## FHIR R4 read API (NFR-4.5.1)

Read only (no create, update or delete route), JSON only (`application/fhir+json`), FHIR 4.0.1. Code:
`backend/app/routers/fhir.py` (routes), `backend/app/services/fhir_resources.py` (mapping),
`backend/app/data/fhir_store.py` (queries).

| Route | Returns | Roles |
|---|---|---|
| `GET /fhir/metadata` | CapabilityStatement | anyone (no patient data, no sign-in) |
| `GET /fhir/Patient/{id}` | Patient; `id` is the patient UUID or the MRN (the admin uses the MRN) | every role |
| `GET /fhir/Patient?identifier=<MRN>` | searchset Bundle with that patient | every role |
| `GET /fhir/Condition?patient=<id>` | diagnoses | physician, nurse |
| `GET /fhir/Observation?patient=<id>[&category=vital-signs\|laboratory]` | vitals and labs | physician, nurse |
| `GET /fhir/MedicationRequest?patient=<id>` | medications | physician, nurse, pharmacist, patient (own) |

- Access is the patient routes' access: the same bearer token, care-team scope and field groups
  (`services/visibility.py`). An off-team or unknown patient is a 403 for every role (the pharmacist, who sees
  every patient, gets the 403 for an unknown or malformed id too). A Patient resource is built from
  `redact_record`, so a field a role cannot see on `GET /patients/{id}` is not in it (the pharmacist gets no
  address or phone; the admin gets the MRN and gender only, with the MRN as the resource id). A resource type
  outside the role's field groups is a 403 (the roles column above).
- Each allowed read writes an audit row (`fhir_read_patient`, `fhir_search_condition`, ...), and each refused or
  failed one a refusal row, as for `/patients`. Errors are OperationOutcome resources, except 429 and 500,
  which keep the app's own JSON body.
- Codes: Condition carries the ICD-10-CM code when the row has one, except for synthetic patients: the generator
  writes a random E10 to E14 placeholder whatever the condition, so their Conditions have `code.text` only.
  MedicationRequest carries the RxNorm code when the row has one. Vital signs carry the LOINC codes of the FHIR R4 vital signs profile (85354-9 blood pressure
  panel with 8480-6 and 8462-4, 8867-4 heart rate, 8310-5 temperature in degF, 2708-6 oxygen saturation, 29463-7
  weight in lb, 8302-2 height in inches), chosen by the vitals column. Labs carry a LOINC code only when
  `lab_results.loinc_code` is filled; the synthetic generator does not fill it, so synthetic labs have
  `code.text` (the test name) and no coding. No code is guessed.
- Every resource has `meta.tag` with its patient's data source (`urn:predictivecare:data-source`), and synthetic
  patients also the HL7 `HTEST` tag (test health data), so a receiving system can tell demo data apart.
- Limits: Observation returns the newest 100 vitals rows and 100 lab rows, with no paging, so its Bundle has no
  `total`. Patient search is by MRN only. No SMART on FHIR or EHR launch yet: the token is the PredictiveCare
  sign-in token. Encounters, allergies and notes are not exposed.

## CDS Hooks (NFR-4.5.3)

The model's risk bands as cards in an EHR's patient view. Read only. Code: `backend/app/routers/cds_hooks.py`.

| Route | What it does | Roles |
|---|---|---|
| `GET /cds-services` | Discovery: one service, `patient-risk`, on the `patient-view` hook | anyone (no patient data, no sign-in) |
| `POST /cds-services/patient-risk` | Takes `hook`, `hookInstance` and `context.patientId`; returns one card per model target | physician, admin (the roles of `POST /predict/{patient_id}`) |

- A card gives the target, its risk band as on the patient page (a probability band when the score is
  calibrated, a rank against the training cohort when it is not, never a probability then), the top 5 factors in
  the narrative's words (`narrative_label` in `app/ml/explain.py`, as on the risk card) with "raises" or "lowers
  the score" and their share, and "Clinician decision required". High (or above typical) is a `warning` card,
  everything else `info`. A patient without enough data gets one `info` card with the reason.
- FR-3.4.1: cards carry no suggestions, actions or links, and their text passes the narrative rules
  (`services/narrative_checks.check_rules`: no dosing, diagnosis or causal wording), checked in
  `backend/tests/test_cds_hooks.py`, factor names included. Factor names name inputs, never the patient's values.
- Access: the care-team scope (off-team or unknown patient: 403), and the admin's redaction (patients by MRN only,
  bands without factors). Other roles get a 403. Each call writes an audit row (`cds_patient_risk`); refused and
  failed calls a refusal row.
- Not yet: the CDS Hooks trust model (an EHR-signed JWT checked against the EHR's keys) and FHIR prefetch; the
  caller uses a PredictiveCare sign-in token, and the service reads its own database.

## HL7 v2 ADT ingestion

NFR-4.5.2. ADT A01 (admit), A03 (discharge) and A08 (update) messages become rows in the existing `encounters`
table. Parser and writes in [integrations/hl7_adt.py](backend/app/integrations/hl7_adt.py) (our own parser, no new
dependency), route in [routers/hl7_adt.py](backend/app/routers/hl7_adt.py). Off unless `HL7_ADT_ENABLED=true`: an
HL7 encounter is real data that the features and the serving date (the day after the latest encounter) read.

- Entry points: `POST /ops/hl7/adt` with `{"messages": ["MSH|^~\\&|...", ...]}` (1 to 100 messages) or
  `{"message": "..."}`, for the machine token (`OPS_TOKEN`) or a signed-in real admin; demo accounts and every other
  role get 403, no or a wrong token 401, and 503 while ingestion is off. From a file:
  `cd backend && HL7_ADT_ENABLED=true python -m app.integrations.hl7_adt feed.hl7` (exit 0 when every message got AA).
- Reads MSH, EVN, PID, PV1 and DG1. Segments end in `\r` (`\n`, `\r\n` and MLLP framing are accepted); the separators
  come from MSH-1 and MSH-2; repetitions (PID-3), components and subcomponents are split, and escape sequences
  (`\F\` `\S\` `\T\` `\R\` `\E\`, `\Xhh\`, formatting codes) are decoded. Batch envelopes (FHS, BHS) are allowed in a file.
- Mapping: the patient is the one whose MRN is PID-3 (the identifier typed MR, else an untyped one). A01 writes a new
  encounter: date PV1-44 (else EVN-6), type from the patient class PV1-2 (E `er`, I `inpatient`, O `office_visit`;
  other classes get AE), reason from DG1 (the admitting diagnosis, else the first), attending doctor PV1-7. The visit
  number PV1-19 is required. A03 sets `discharge_disposition` (PV1-36, else `discharged`); A08 updates the fields it
  carries, and `""` clears an optional one. Both reach only the encounter that the HL7 A01 of the same sender
  (MSH-3, MSH-4), patient and visit created. One older (MSH-7) than a message already applied to that encounter
  changes nothing (AA, outcome `stale`).
- One ACK per message (`ACK^<event>^ACK`, MSA-2 the original control ID). AA: stored; a duplicate (the same MSH-10
  from the same MSH-3 and MSH-4 writes once); or an unknown MRN, which is left out (a feed carries every patient, only
  enrolled ones are kept). AE, with nothing written, so a resend can succeed later: a malformed message, an A03 or A08
  with no HL7 admit for the visit, or a second A01 for the same visit.
- Additive: a new table `hl7_adt_messages` ([data/models_hl7.py](backend/app/data/models_hl7.py)) marks which
  encounters came from HL7 (`source` `hl7v2`, sender, control ID, event, visit number). Encounter rows written any
  other way are never changed or deleted. Each message is its own transaction; two unique keys (sender and control ID;
  one A01 per sender, patient and visit) keep concurrent copies to one write.
- Privacy: logs and the audit trail (`hl7_adt_ingest`, one row per message, with the patient when matched) carry the
  control ID, event, ACK code and outcome only, never message text; a bad request body gets a 400 (over 8 MB, 413)
  that does not echo it.
- Limits: no MLLP listener (a feed engine posts to the route); A02 transfers, A04 registrations and merges are not
  read; the encounters table has no discharge date, so A03 records the disposition only; the visit number is PV1-19's
  first component (its assigning authority is not read); HL7 encounters do not update the claim reliability that a
  recorded ER visit does.

## Deploy

- The backend image is `backend/Dockerfile`; it starts `uvicorn app.main:app` (`app.main_pg:app` still works as an
  alias). The Railway service `predictive-care-api` has its root directory set to `backend`.
- Variables: `DATABASE_URL`, `DATABASE_URL_SYNC`, `JWT_SECRET` (32 characters or more in production),
  `ENVIRONMENT=production` (if it is missing, the `RAILWAY_ENVIRONMENT_NAME=production` that Railway sets counts as
  production and startup logs an error),
  `RATE_LIMIT_TRUSTED_PROXIES=1` (see [Rate limits](#rate-limits)), `EMAIL_PROVIDER` (required in production, see
  [Patient email sign-up](#patient-email-sign-up)),
  `FRONTEND_URL=https://predictive-care.vercel.app`, `DEMO_LOGINS=true` for the public demo, `GROQ_API_KEY`,
  `OPS_TOKEN` for `/ops`, and the pools from [Database connections](#database-connections): `DB_POOL_SIZE=40`,
  `DB_MAX_OVERFLOW=20`, `DB_SYNC_POOL_SIZE=5`, `DB_SYNC_MAX_OVERFLOW=5`. The models volume is mounted at
  `/app/data/models`, the default `MODEL_DIR`. `MFA_ENCRYPTION_KEY` (required whenever real staff sign in:
  two-factor is required for them, and without the key enrolment is refused, so they can open only the setup page).
  Optional: `NARRATIVE_PROVIDER`, `BEDROCK_MODEL_ID`, `AWS_REGION`, `GUARDRAIL_ID`, `GUARDRAIL_VERSION`,
  `BEDROCK_DAILY_CAP`, `GUARDRAIL_DAILY_CAP`, `MODEL_S3_URI`, `MODEL_VERSION`, `DRIFT_MAX_PATIENTS`, `TRUST_UNVERIFIED_THRESHOLD` (default 0.6). AWS policy:
  [infra/aws/](infra/aws/README.md).
- Deploys are automatic: [deploy.yml](.github/workflows/deploy.yml) runs when the CI workflow (lint, test,
  narrative-eval) succeeds for a push to `main`, or by hand from `main`. It checks out the commit CI passed, installs
  the Railway CLI, runs `railway up --service predictive-care-api --detach` from the repo root, waits for that
  deployment to reach `SUCCESS`, then polls `/health` until it answers 200.
- The frontend deploys the same way: [deploy-frontend.yml](.github/workflows/deploy-frontend.yml) runs when CI succeeds
  for a push to `main`, or by hand from `main`. It checks out the commit CI passed, installs a pinned Vercel CLI and,
  in `frontend/`, runs `vercel pull --yes --environment=production` (project settings and production environment
  variables), `vercel build --prod` and `vercel deploy --prebuilt --prod`, then polls
  https://predictive-care.vercel.app until it answers 200 (up to 10 minutes). The build runs on GitHub, so Vercel's
  GitHub app does not need access to the repo. Two frontend deploys never run at the same time.
- Both deploy workflows first ask the GitHub API for a successful CI run of that exact commit on a push to `main`
  (`actions: read`, the workflow's own token) and stop with an error when there is none, so a manual run never
  deploys a `main` head whose CI has not finished or failed, and a pass on another commit or a pull request does not
  count. Tests: `backend/tests/test_deploy_ci_gate.py`.
- GitHub settings for the workflows:

  | Workflow | Secrets | Variables |
  |---|---|---|
  | deploy.yml | `RAILWAY_TOKEN` (a Railway project token for production) | `API_BASE` |
  | deploy-frontend.yml | `VERCEL_TOKEN` (a Vercel access token for the team that owns the project) | `VERCEL_ORG_ID`, `VERCEL_PROJECT_ID` |
  | monitor.yml | `OPS_TOKEN` (same value as on Railway) | `API_BASE` |
  | retrain.yml | `OPS_TOKEN` | `API_BASE` |
  | notify.yml | `OPS_TOKEN` | `API_BASE` |

  `API_BASE` is the public API address, for example `https://<service>.up.railway.app`. `VERCEL_ORG_ID` and
  `VERCEL_PROJECT_ID` are the `orgId` and `projectId` in `frontend/.vercel/project.json` after running
  `vercel link --project predictive-care` in `frontend/`, or the Team ID and Project ID on the Settings > General
  pages of the Vercel dashboard. Each workflow skips with a notice when its secret is missing.
- To plant the outcome signal in an existing database without regenerating it, run once in the backend
  service: `python -m app.data.rearrange_outcomes --dry-run` (writes nothing), then
  `python -m app.data.rearrange_outcomes`, then retrain. A second run changes 0 rows.
- The API only loads a hashed `models-<version>.pkl` named in `current.json`; until one exists, predictions show
  "Models not loaded". `POST /ops/retrain` (or `python -m app.ml.train` in the service) creates it. `/health` reports
  `models_loaded` and `model_version`.

### Database connections

The API process has two connection pools, each with its own settings. A pool keeps up to `pool_size` connections
open and opens up to `max_overflow` more under load, so one process can hold the sum of all four values.

| Setting | Default | Production (Railway) | Used by |
|---|---|---|---|
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | 20 / 10 | 40 / 20 | The async engine: every API request (its reads, its writes and its audit row) |
| `DB_SYNC_POOL_SIZE` / `DB_SYNC_MAX_OVERFLOW` | 5 / 5 | 5 / 5 | The sync engine: login and sign-up account lookups, `/ops/retrain` training, `/ops/drift`, and the scripts (`app.ml.train`, `app.data.*`) |
| `DB_CONNECTION_RESERVE` | 10 | 10 | Left free for Postgres's reserved superuser slots, `psql`, and a script run in the service shell (its own sync pool, 5 + 5) |

The production values come from the [load test](docs/load/load-stress-2026-11-28.md): 40 + 20 took 80 users from 84
to 140 requests per second and p95 from 3.2 s to 1.05 s. Before this split both engines read `DB_POOL_SIZE` and
`DB_MAX_OVERFLOW`, so setting 40 + 20 would have allowed 120 connections, more than Postgres's default
`max_connections` of 100. Now it is 40 + 20 + 5 + 5 = 70, plus the reserve of 10 = 80.

At startup `init_db()` reads `SHOW max_connections`. If the pools plus the reserve would not fit, it logs a warning
naming both totals and caps the two overflows (in proportion, pool sizes unchanged) so they do; if the pool sizes
alone do not fit, both overflows go to 0 and the warning says to lower `DB_POOL_SIZE`. If the value cannot be read,
the pools are used as configured. [Tests](backend/tests/test_db_pools.py) cover the settings and the cap.

Run one uvicorn worker (the Dockerfile does). Each worker has its own pools, so N workers need N times the
connections, and while `RATE_LIMIT_STORAGE_URI` is `memory://` each worker also counts rate limits on its own, so
N workers would give every account N times its budget. During a deploy the old and new containers overlap for a
short time; pools open connections only when needed, so that matters only under heavy load.

### Patient email sign-up

`/signup` asks for an email, `/signup/verify` verifies it on a button press (link scanners open links, so the
page calls the API only when the person presses Verify), and `/signup/complete` sets a password and links one
existing, unclaimed synthetic patient (never a new patient row), shows its MRN and signs the patient in, with a
button to the portal's patient home `/portal/patient`. The login page links new patients to `/signup`. API:
`POST /onboarding/start`, `POST /onboarding/verify` (token in the body), `POST /onboarding/complete`.

Credential model: the login username is the verified email, lowercased. The password is hashed with bcrypt
(passlib, the same `CryptContext` as `AUTH_USERS`) and stored in `patient_accounts.password_hash`; the row also
holds `email`, `email_verified_at` and the claimed `patient_id` (unique). The account signs in on the normal
login page through `/auth/login` with the `patient` role and is not a demo account. Demo patient logins
(`patient1` to `patient3`) are unchanged: password = username, in the in-memory user table. The API adds the
`password_hash` column and the unique index on `patient_id` at startup if an older table lacks them.

Email provider, on the Railway service `predictive-care-api`:

| Setup | Variables |
|---|---|
| Demo, no mail (default outside production) | `EMAIL_PROVIDER=console`: the API returns the link and `/signup` shows it with a demo mode note. In production an unset `EMAIL_PROVIDER` is refused (sign-up, invites and reset are off and the log names the variable); console works there only when set on purpose |
| Brevo API (for Railway) | `EMAIL_PROVIDER=brevo`, `BREVO_API_KEY` (Brevo API key, not the SMTP key), `EMAIL_FROM` (a Brevo-verified sender), optional `EMAIL_FROM_NAME` (default PredictiveCare), `ONBOARDING_VERIFY_URL=https://predictive-care.vercel.app/signup/verify`. Sends over HTTPS because Railway blocks outbound SMTP ports (587, 2525 and 465 time out from the service). |
| SMTP (hosts that allow it) | `EMAIL_PROVIDER=smtp`, `SMTP_HOST`, `SMTP_PORT` (587, STARTTLS), `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM` (an address the service lets you send from), `ONBOARDING_VERIFY_URL=https://predictive-care.vercel.app/signup/verify` |
| Amazon SES (later) | `EMAIL_PROVIDER=ses`, `EMAIL_FROM` (a verified SES identity), `AWS_REGION`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` (an IAM user allowed `ses:SendEmail`), optional `SES_CONFIGURATION_SET`, `ONBOARDING_VERIFY_URL=https://predictive-care.vercel.app/signup/verify`; remove the `SMTP_*` variables |

With SMTP or SES the API never returns the link, so the page shows only the generic "check your email" answer.
A missing required variable is logged by name at startup and the onboarding routes answer 503; the rest of the
API keeps running. The email has the subject "Verify your PredictiveCare email", a plain-text and a simple HTML
part, and a synthetic-data disclaimer.

---

## Code map

Each function below has a `# What it does` / `# Catch it` / `# Card` header and `# STEP` / `# LOOP` / `# DECISION` /
`# RETURN` comments matching the boxes in its card's flowchart ([a test](backend/tests/test_cards.py) checks this).

| Box | File | The move |
|---|---|---|
| Time split | [ml/train.py](backend/app/ml/train.py) `time_split` | Cohort split by enrolment date: sort, cut 70/10/20, most recently enrolled last ([card](docs/cards/time-split.md)) |
| One target | [ml/train.py](backend/app/ml/train.py) `train_target` | Choose, calibrate and threshold on calibration; read test once ([card](docs/cards/train-target.md)) |
| Calibration | [ml/train.py](backend/app/ml/train.py) `fit_calibration` | Isotonic or sigmoid by CV Brier, or skip and say why ([card](docs/cards/calibration.md)) |
| Model file | [ml/artifacts.py](backend/app/ml/artifacts.py) `load_bundle` | Hash the bytes, compare, only then unpickle ([card](docs/cards/verified-artifact.md)) |
| SHAP check | [services/narrative_checks.py](backend/app/services/narrative_checks.py) `check_shap` | Each named feature: in top 5, same sign, in size order ([card](docs/cards/shap-check.md)) |
| Narrative chain | [services/narratives.py](backend/app/services/narratives.py) `narrate` | Cache, Guardrails, provider then fallback, checks; template on any no ([card](docs/cards/narrative-chain.md)) |
| Yes-streak | [services/trust_score.py](backend/app/services/trust_score.py) `consecutive_yes_streak` | One pass, reset on a miss ([card](docs/cards/yes-streak.md)) |
| Role check | [services/auth.py](backend/app/services/auth.py) `require_role` | Role allowed, then action permission with the demo flag ([card](docs/cards/rbac-demo.md)) |
| Patient scope | [services/visibility.py](backend/app/services/visibility.py) `authorize_patient` | MRN to id, own record, care-team row, else 403; redact on the way out ([card](docs/cards/visibility.md)) |
| Planted risk | [data/rearrange_outcomes.py](backend/app/data/rearrange_outcomes.py) `planted_risk` | Documented rule from pre-index features only ([card](docs/cards/planted-risk.md)) |
| Rearrange | [data/rearrange_outcomes.py](backend/app/data/rearrange_outcomes.py) `rearrange_encounters` | Seeded weighted draw moves acute types; rows and counts kept ([card](docs/cards/rearrange-outcomes.md)) |

## Requirements status (acceptance re-run of 2026-12-04)

Source: the staging acceptance re-run of 2026-12-04 against `PredictiveCare_Requirements_v2.md`, 37 FR and NFR rows,
checked live on staging (API and site) at main 2a3c115 (PR #136), live model `20261129T024855Z-a230e92`. Counts:
9 PASS, 4 PASS (tests only), 19 PARTIAL, 1 FAIL, 3 NOT BUILT, 1 not checked. "Tests only" means the repo's tests
prove the row but it was not seen working on staging. PR #137 (caregiver portal) and PR #138 (wearables feed) merged
after the re-run; what they add is marked "tests only" below until a re-run checks it.

| Class | Rows |
|---|---|
| PASS | FR-3.2.2 Yes / No / Snooze with a reason for a No; FR-3.2.4 a low-trust Yes held as Unverified until a clinician decides; FR-3.2.5 archetypes; FR-3.3.3 no auto-scheduling with a logged decision; FR-3.4.1 never acts on its own; FR-3.4.4 top 5 factors in plain words with percent shares on `/predict` and the risk card; NFR-4.4.3 on-demand scoring under 500 ms; NFR-4.5.1 FHIR R4 read API (CapabilityStatement, Patient, Condition, Observation, MedicationRequest); NFR-4.5.3 CDS Hooks `patient-risk` service |
| PASS (tests only) | FR-3.4.2 overrides with a reason (the retraining feed from 200 overrides on); NFR-4.1.4 drift (PSI, KS, AUC drop, CBPE estimate): the live values need the machine token; NFR-4.4.2 nightly batch scoring (`batch-score.yml`): no run on staging yet, so list rows read "not scored yet"; NFR-4.5.2 HL7 v2 ADT A01, A03 and A08 ingestion: the staging route answers 503 until `HL7_ADT_ENABLED=true` |
| PARTIAL | FR-3.1.1, FR-3.1.3, FR-3.1.4, FR-3.1.5 next-illness top 3 (a candidate, off unless `NEXT_CONDITIONS_ENABLED=true`; test top-3 hit rate 0.664 against 0.70), FR-3.2.1, FR-3.2.3 (a device signal from the wearables feed behind `TRUST_DEVICE_SIGNAL`, off, since #138: tests only; no outcome component), FR-3.3.1, FR-3.3.2, FR-3.3.4, FR-3.4.3, NFR-4.1.1, NFR-4.1.3, NFR-4.1.5 (race and ethnicity groups, selection and true positive rate gaps in code; the live model has no `bias_audit` yet; no quarterly schedule at the re-run), NFR-4.2.1 (HL7 ingestion off; a simulated wearables feed, read only, since #138: tests only; no claims or pharmacy feed), NFR-4.2.2, NFR-4.2.3, NFR-4.3.1, NFR-4.3.2, NFR-4.4.1 |
| FAIL | NFR-4.1.2 model quality targets (test ROC-AUC 0.656 care need 30d against 0.78, 0.652 ER against 0.75). Its next-illness part (top-3 hit rate 0.70) is not reachable on synthetic data (generator plants no next-diagnosis pattern; ceiling 0.667); judged on real data only, and no structure is planted to reach it |
| NOT BUILT | FR-3.1.2 condition, season, surgery and lab-trend inputs; FR-3.3.5 caregiver portal at the re-run (built after it in #137: a patient-granted, read-only view of reminders, adherence rates and approved visits; tests only); NFR-4.3.3 GovCloud hosting |
| not checked | NFR-4.4.4 uptime (needs long-term monitoring) |
| Research seeds, not FRD rows | Fairness rates by group and the risk card note (#134): in code and tests; on staging the note reads "Not audited for this model version" because the live model has no bias audit. Clinician reliance (#135): decision metadata in the audit rows and `GET /oversight/reliance`, served on staging; the numbers are proven by tests only |

What is live, what is a candidate and what is not built:

- Live model (staging `20261129T024855Z-a230e92`; production reported `20261130T203047Z-nogit` on 2026-12-02): three
  targets, `er_visit_30d` (LightGBM), `care_need_30d` and `care_need_90d` (logistic regression), on the 17 features in
  `train.FEATURE_COLS`. `/health` and `/models/metrics` are the source for the version and its numbers.
- Candidates in code, not served with today's settings (each reaches training and serving only through a setting
  that is off, see [Training settings](#training-settings-all-off)): the 7-day and 14-day labels (`app/ml/horizons.py`), the history inputs
  `prior_er_12m`, `prior_acute_12m`, `severity_index` and the appointment input `missed_appts_90d`
  (`train.HISTORY_FEATURE_COLS`, `train.APPOINTMENT_FEATURE_COLS`), the trend inputs (`train.TREND_FEATURE_COLS`, PR
  #142; serving can compute these 16 inputs, see [Servable inputs](#servable-inputs), but no live model reads them),
  the fixed-average tree ensemble and the stacked meta-learner (`train.fit_stacked`, PR #142). The simulated
  `appointment_history`, `wearable_daily` and `sdoh_events` tables are not model inputs: none is in `FEATURE_COLS` or
  `/predict` (`wearable_daily` is shown read only by the wearables feed, PR #138). The next-illness top 3 model (PR
  #136) is served only with `NEXT_CONDITIONS_ENABLED=true`, off by default.
- Not built: the three NOT BUILT rows above (FR-3.3.5 built after the re-run, in PR #137; FR-3.1.2's inputs exist as
  candidates since PR #142, not served), an outcome component of the trust score (FR-3.2.3; a device component exists behind
  `TRUST_DEVICE_SIGNAL`, off), push and SMS channels (email only), automated corroboration of a low-trust Yes.

Changed in PR #125 (on staging; the 2026-12-04 re-run checked it there, FR-3.4.2's retraining feed on tests only, and
the classes above include it): FR-3.4.4 top 5 factors with a percent share; FR-3.2.2 snooze time in the dose times' clock;
NFR-4.1.5 race and ethnicity groups and review flags in the bias audit; FR-3.4.2 and FR-3.4.3 override and rating
forms on the clinician patient page; FR-3.2.3 a 60-day rate in the trust score; FR-3.1.3 the outcome rate of held-out
patients with similar scores, with its 95% interval, on /predict and the risk card (method in the model card); FR-3.2.1 dose reminder tiers behind
`NOTIFY_DOSE_TIERS` (off by default); FR-3.3.2 follow-up window and visit type from the requested target and band; FR-3.3.1 adherence and trust
sorts on the patient list.

Changed in PR #133 (on staging; the 2026-12-04 re-run checked it there, tests only, because no batch run had happened
on staging yet and list rows read "not scored yet"; a first staging run right after the re-run scored 10,000 patients in
9.6 s, 30,000 rows, status succeeded, so the next re-run can check it live): NFR-4.4.2 nightly batch scoring with stored scores and run times
([Nightly batch scores](#nightly-batch-scores-nfr-442)); FR-3.3.1 the stored band, model version and scored date on
physician and admin list rows.

Changed in PR #136 (on staging and off by default; the 2026-12-04 re-run checked it there, FR-3.1.5 PARTIAL): FR-3.1.5 a
next-illness top 3 candidate, `app/ml/next_conditions.py`, with its numbers in
[docs/metrics/next-illness-and-gate-2026-12-04.md](docs/metrics/next-illness-and-gate-2026-12-04.md). It is served
only with `NEXT_CONDITIONS_ENABLED=true` and `NEXT_CONDITIONS_SHA256` set to the sha256 of `next-conditions.pkl` in
the model directory (written by `backend/scripts/next_conditions_experiment.py --model-dir`); `/predict` and the
patient record then add `next_conditions` for the full clinical view (physician, nurse) only, and the risk card shows
"Possible new conditions in the next 12 months". With the defaults nothing changes. On the synthetic data its top-3
hit rate equals the frequency baseline (the generator plants no next-diagnosis structure), below the 0.70 target.

Changed in PR #142 (candidates only, not served; the live model, its targets, thresholds, selection and the gate
default `pair` are unchanged): FR-3.1.2 and NFR-4.2.2 trend inputs (`train.TREND_FEATURE_COLS`: same-condition-group
visits, season, days since surgery, HbA1c and creatinine slopes, rolling 30/60/90-day vitals, all from rows before
the index date); NFR-4.1.3 a stacked meta-learner (`RiskModel` algorithm `stacked`, weights from out-of-fold
log-odds on the training slice; not in `fit_candidates`, which adds it only with `TRAIN_STACKED_CANDIDATE`, off); and `backend/scripts/retrain_candidates_experiment.py`,
which trains every candidate on the 30/90-day and 7/14-day targets, writes candidate bundles that store the bias
audit, the Venn-Abers slice and the CBPE reference (never `current.json`), and runs the gate under `pair` and the
soft rule. Numbers and the gate decisions:
[docs/metrics/retrain-candidates-2026-12-05.md](docs/metrics/retrain-candidates-2026-12-05.md). Serving then built
only `FEATURE_COLS`; it can compute all 33 inputs since the change below.

### Servable inputs

Serving can compute all 33 inputs (`train.SERVING_INPUT_COLS`): the 17 live ones plus the 16 candidates
(`train.CANDIDATE_INPUT_COLS`: history, missed appointments and trends), with training's own queries and builders and
only from rows dated before the scoring date. One switch decides when: `apply_bundle` turns it on when a served model
reads one of the 16, and then both paths add them, one patient (`/predict`, the patient page, list risk, CDS Hooks)
and the population (`drift.load_live` and `load_labelled`: nightly batch, risk sort, drift and AUC checks, alerts,
bias audit). The live model reads none of them, so with it serving runs the same queries as before. A model bundle
that names an input serving does not provide is flagged with a logged error at load and refused at every score,
never scored as if the input were 0. The live model, its selection, thresholds and the gate default are unchanged,
and nothing was promoted. Checks: a Postgres parity test (for the same patients and date every one of the 33 equals
the training input, on both paths), a leakage test (rows on or after the scoring date change nothing), and the live
bundle's serving scores, bit-for-bit the same before and after on a local database. Time per patient for the
`/predict` work in process (feature queries, three targets, SHAP; local Postgres 16, 2,000 synthetic patients, median
of 200 patients, two runs): 10.2 to 11.8 ms before and 10.6 to 10.7 ms after with the live model; 20.1 to 20.4 ms
with a model that reads all 33 (six more queries). Scoring every patient (the batch path) took 0.15 s with the live
model before and after, and 1.0 to 1.1 s with all 33. There is no SQLite serving path.

## Known limits

| Limit | Impact |
|---|---|
| Synthetic data; the feature-outcome link is planted by a documented rule | Metrics show the pipeline recovers a known signal; nothing here says how the model would do on real patients |
| Demo cohort of 10,000 synthetic patients | Test ROC-AUC 0.62 to 0.66 on a planted signal; no external validation |
| Bias audit (archetype, age band, gender, insurance, race, ethnicity) not yet in the live model's metrics | The live numbers appear after the next training run; the quarterly live audit (bias-audit.yml) reports `not_enough_labels` until outcome windows after the model's data end have closed |
| Narrative cache and daily caps are in-process; rate limits are too unless `RATE_LIMIT_STORAGE_URI` points at Redis | Each worker counts separately; restarts reset them |
| Live Bedrock and Guardrails calls unverified; the app's Groq client is stub-tested | Groq prompts were run live only through the CI eval |
| JWT in `localStorage`, no SSO | See [SECURITY.md](SECURITY.md) |
| Ingest uses ORM inserts | Large cohorts (100K patients) take hours to load |
| Retraining runs inside the API process | Requests slow down while it trains; one worker only, or two runs could overlap |
| Drift is anchored on the data's latest encounter | On an unchanged synthetic database the check compares a population with itself; the simulated clinic (`app.sim.clinic`) moves the data, with simulated drift and outcomes |

## About the coder

Built by [Sushant Joshi](https://github.com/SushantTusharJoshi), an AI engineer. The narrative eval gate here uses
[llm-eval-kit](https://github.com/SushantTusharJoshi/llm-eval-kit), another of my repos.
