# Simulated clinic

`app/sim/clinic.py` moves the synthetic cohort forward one day at a time, so the drift check and the AUC check
see real change and real outcomes after the model's data end. Without it the demo database stops on the day it
was generated (2026-08-21 on production): the drift check compares a population with itself and the AUC check
never gets a label.

```bash
cd backend
python -m app.sim.clinic status                     # ledger: first and last simulated day, rows per table
python -m app.sim.clinic catchup --dry-run          # simulate from the data's end through yesterday, write nothing
python -m app.sim.clinic catchup                    # the same, written
python -m app.sim.clinic catchup --to 2026-10-01    # through a given day (never today or later)
python -m app.sim.clinic daily                      # the cron job: catch up through yesterday, usually one day
python -m app.sim.clinic catchup --drift-scale 0    # first run only: no drift (a control)
```

Check the printed origin before the first real run: it is the first simulated day, and every later run keeps it.
It is the day after the last encounter of a synthetic patient. If that encounter lies after the ingested data
(the latest vital the simulator did not write; only the ingest writes vitals), for example a visit recorded
through the app today, the simulator refuses and asks for `--origin YYYY-MM-DD`, so a late visit cannot silently
skip the catch-up.

## What it writes

For patients of the original ingest only, per simulated day. The ingest leaves no batch marker (creation times and
the MRN order reflect when rows were copied), and a patient staff create through `POST /patients` keeps the default
source `synthetic`, so the cohort is: `source` not `signup`, at least one dose report in the year before the
simulation starts, and no `create_patient` row in the audit log (that route always writes one).

| Table | Rows | Provenance |
|---|---|---|
| `adherence_events` | dose self-reports: taken or not, taken time, response latency, channel | seeded id (`app.sim.provenance`) |
| `pharmacy_refills` | refills when the supply plus the patient's usual gap has run out | seeded id (`app.sim.provenance`) |
| `vitals` | about every 30 days, for patients that have vitals | seeded id (`app.sim.provenance`) |
| `encounters` | ER and urgent care visits (the outcomes), and the attended booked visits | seeded id (`app.sim.provenance`) |
| `appointment_history` (new) | booked office or telehealth visits, `attended` or `missed`; an attended one names its encounter | `source = 'simulated'` |
| `wearable_daily` (new) | simulated wearables feed: steps, resting heart rate, sleep hours (40% of patients) | `source = 'simulated'` |
| `sdoh_events` (new) | a new social risk factor a patient gains (the SDOH shift) | `source = 'simulated'` |
| `sim_days` (new) | the ledger: one row per simulated day with the seed, the drift settings, the calibration and the row counts | |
| `sim_rows` (new) | one row per simulated row id in the four existing tables, for days written before the seeded-id form only; new days add nothing here | |

Add-only: no existing row is updated or deleted, and no existing column changes (the new tables come from
`create_all`, at API startup or on the simulator's first run). `patients.n_sdoh_risks` is never updated; a new
social risk factor lives in `sdoh_events`.

## Provenance in the existing tables

The four existing tables have no provenance column. A simulated row's id is `draws.row_ids(seed, stream, day,
key, extra)`: a hash of the ledger's seed, the table's stream, the simulated day and the patient (for a refill the
patient and the medication, for a dose report also the medication's position). Ids are not contiguous, so ranges
would not work, and the UUID version (8) alone is not exact: an app or import id can be version 8 too (a test adds
md5 ids on simulated days, some of them version 8). The row already holds the patient, the medication and its date
(always the simulated day), and the ledger holds the seed and the day, so the id can be recomputed and compared.

Each ledger row says which form its day used, in `sim_days.config` key `provenance`:

| Form | Days | Stored per simulated day |
|---|---|---|
| `rows` (or no `provenance` key) | days written before this form; kept and read as written, never rewritten | one `sim_rows` row per simulated row |
| `seeded-ids` | every new day, and every day on a database that had none | nothing beyond the ledger row (seed and per-table counts) |

The id code is frozen: `draws.row_ids`, `bits`, `_scalar_key`, `patient_keys`, `clinic._name_key` and the stream
names in `draws.ID_STREAM` must stay byte-for-byte the same, and `tests/test_clinic_sim.py` pins their outputs.
Each `seeded-ids` ledger row also records `id_scheme` (now 1); provenance refuses, with a clear error, to recompute
a day whose `id_scheme` it does not know. Changing the id code means a new `ID_SCHEME` and code that still reads
the old one.

One helper answers both forms, for docs, tests and ad hoc checks:

```python
from app.sim import provenance
with engine.connect() as conn:
    provenance.is_simulated(conn, "encounters", encounter_id)   # one row: True or False
    ids = provenance.simulated_ids(conn, "encounters")          # every simulated id of a table, both forms
```

To leave simulated rows out of a query on an existing table, exclude `simulated_ids(conn, table)`. For a page of
rows, `simulated_among(conn, table, ids)` answers the same for just those ids (it reads the ledger, `sim_rows` for
those ids, and those patients' rows on those days only). The patient record uses it: every row of
`recent_adherence`, `vitals` and `encounters` in `GET /patients/{id}` and `GET /patients/me`, and of `refills`, has
`simulated` (true or false; left out only if provenance cannot be read, which is logged), and the clinician patient page (`/patient/[id]`) and the
pharmacy view show a "Simulated" label on those rows (the dose chart says how many of its reports are simulated).
Each medication's `recent_adherence` in `GET /patients/{id}/reminders` carries the same flag, and the Reminders tab
labels the dose reports behind "Taken, last 7 days" and "Missed on" the same way, with the same count line.
The new tables (`appointment_history`, `wearable_daily`, `sdoh_events`) are not shown on any page yet. A
`seeded-ids` day finds exactly as many simulated rows per table as its ledger `counts` say (a test checks it), so a
foreign row is never counted and a simulated one never missed. `python -m app.sim.clinic status` (and the
`simulation` section of `/ops/drift`) gives the number of days in each form.

Measured locally (2026-12-02, Postgres 16, 2,000 generated patients, 30 simulated days, the same rows in both runs:
73,130 dose reports, 550 encounters, 2,034 vitals, 1,980 refills):

| Form | `sim_rows` rows | `sim_rows` size | `sim_days` size | Database size |
|---|---|---|---|---|
| `rows` | 77,694 | 9,207,808 bytes (8.8 MB) | 73,728 bytes | 1,115,823,127 bytes |
| `seeded-ids` | 0 | 16,384 bytes (the empty table and its index) | 73,728 bytes | 1,106,631,703 bytes |

Provenance storage for those 30 days drops from 9.28 MB (`sim_rows` plus `sim_days`) to 0.09 MB (`sim_days`
only, which both forms write), 99%. Recomputing all 77,694 simulated ids with `simulated_ids` took 3.1 seconds.

Seeded and idempotent: every draw is a hash of (seed, stream, day, patient), not the next number of a shared
generator (`app/sim/draws.py`), and row ids are derived the same way (UUID version 8). Each day is written in one
transaction with its ledger row; a day in the ledger is never simulated again. A run holds a Postgres advisory
lock, so two runs cannot interleave. A test checks that one run through a day writes exactly the same rows as
four shorter runs through the same day.

## Generative assumptions

The same as `app/data/ingest_synthea.py` unless marked new.

- Doses: each patient keeps the medications and the reporting cadence (every 1, 2 or 3 days) of their last 90
  days, continuing after their last report. A day's rate is gauss(archetype rate, archetype spread) clipped to 0
  to 1 (`ARCHETYPE_RATES`); each medication is taken with that probability; latency abs(gauss(15, 10)) minutes;
  taken time 06:00 to 22:59; response YES, or one of NO, NO_RESPONSE, SNOOZE; channel one of app, sms,
  smart_pillbox, manual; confidence archetype rate + gauss(0, 0.1); 90% missed alerts; 5% clinician verified.
- Refills: the gap after a fill is supply + the archetype gap (0, 2, 7, 15 days; 0 to 20 for erratic) +
  randint(-3, 10) days.
- Vitals: about every 30 +- 5 days, the generator's uniform ranges.
- Visits: a patient visits on a day with probability (their original encounters / days of their history). A
  visit is acute with the ground-truth probability below; an acute visit is ER or urgent care (the original data
  has no inpatient rows). Other visits are booked office (3 in 4) or telehealth visits, the generator's type mix.
- New: a booked visit is missed with probability 0.5 x (1 - the day's dose-taking propensity) + 0.15 per new
  social risk factor. A missed visit has no encounter.
- New: wearables from age, diagnosis count, smoking, social risk factors and the season. Not a model feature and
  not read by the ground truth.

## Ground truth, and why it is independent of the model

`app/sim/truth.py`. Outcomes never come from the deployed model's scores: `app/sim` imports nothing from `app.ml`
or `app.main`, and a test checks that importing the simulator loads no model code. The hidden risk is the
documented planted rule the original outcomes were built with (`app.data.rearrange_outcomes.planted_risk`: age,
chronic diagnoses, smoking, SDOH count, BMI extremes, poor and erratic adherence), evaluated each day on the
patient's own data before that day, plus 0.35 (the rule's SDOH weight) per new social risk factor.

The original data makes an encounter acute when 1.5 x risk + Gumbel noise is among the top keys. For a large table
that is a threshold, so here a visit is acute with probability 1 - exp(-exp(1.5 x risk - tau)), with tau set so
the visit-weighted acute share equals the original encounters' (0.337 locally). An acute visit is ER with the same
form and its own threshold, matching the original ER share among acute visits (0.498 locally).

The model was fitted to labels drawn from this rule, so it is an estimate of the truth; the live AUC measures how
well that estimate ranks outcomes drawn fresh, with their own noise, from data it never saw. The new social risk
factors raise the true risk while the model only sees their effect on adherence, a documented source of error.

Fidelity, measured on the local no-drift run (5,000 patients): the label rates of the first simulated window
against the last original window are 4.90% against 4.84% (ER in 30 days), 9.96% against 8.94% (care need in 30
days) and 22.98% against 22.80% (care need in 90 days). The planted risk ranks the simulated outcomes slightly
less well (ROC-AUC 0.859, 0.749, 0.763) than the original ones (0.879, 0.755, 0.774), because the original rule
scored each patient once while the simulation rescores the risk every day.

## Drift

All terms are multiplied by `--drift-scale` (default 1; 0 turns drift off). The scale and the settings are kept in
the ledger, and a later run without `--drift-scale` keeps the ledger's.

| Term | Default |
|---|---|
| Seasonal dip in dose-taking propensity | up to 10 points, a raised cosine 120 days either side of 25 December (0 before 27 August) |
| Gradual decline in propensity | 3 points per year since the first simulated day |
| SDOH shift | a patient gains a new social risk factor with probability 0.0005 a day (at most 3); each one: propensity minus 10 points, response latency plus 10 minutes, refill gaps plus 7 days, missed visits plus 0.15, hidden risk plus 0.35 |

## Local evidence (2026-12-02)

A local Postgres 16 with 5,000 patients loaded the way the README does (`ingest_synthea --fallback`, outcome
rearrangement included), with the generator's clock pinned to 2026-08-21 so the data ends where production's does.
A model trained on it (`python -m app.ml.train`, `as_of` 2026-08-21), then `catchup` through 2026-12-02: 103 days,
619,367 dose reports, 4,626 encounters, 17,228 vitals, 17,117 refills, 3,407 booked visits, 200,541 wearable days,
268 new social risk factors, in 31 seconds. The database grew by 236 MB (about 2.3 MB a simulated day for 5,000
patients).

`GET /ops/drift` from the local API after the catch-up:

| Item | PSI | KS D | Status |
|---|---|---|---|
| adherence_trend | 0.481 | 0.308 | PSI drift, KS flag |
| adherence_rate_90d | 0.236 | 0.124 | PSI watch, KS flag |
| avg_response_latency | 0.018 | 0.040 | ok |
| every score | 0.008 to 0.012 | 0.033 to 0.049 | ok |
| columns the simulator does not write (age, BMI, diagnoses, medications, insurance) | 0.000 | 0.000 | ok |

| Target | Live AUC | Test AUC | Live minus test, 95% | Labelled | Positives | Status |
|---|---|---|---|---|---|---|
| er_visit_30d | 0.8145 | 0.8461 | -0.059 to -0.008 | 5,000 | 245 | drop |
| care_need_90d | 0.7408 | 0.7532 | -0.027 to 0.002 | 5,000 | 1,173 | ok |
| care_need_30d | 0.7158 | 0.7078 | -0.014 to 0.029 | 5,000 | 499 | ok |

The same catch-up with `--drift-scale 0` (the control): every PSI below 0.014, no KS flag, status `ok`. The
er_visit_30d `drop` is the same in both runs, so it is not drift: the first 30-day window ends before the seasonal
dip starts. Part of it is the slight weakening measured above; the rest is the test AUC itself, which comes from 36
positives in the test slice.

Then the Railway monitor job, unchanged (`OPS_JOB=monitor python infra/railway/ops-cron/ops.py` against the local
API):

```
drift status=drift model=20261202T145733Z-193383b n_live=5000 drifting=adherence_trend storage=ok 76.6%
retrain started run_id=725521a0e58f trigger=drift
retrain run_id=725521a0e58f trigger=drift state=succeeded previous_version=20261202T145733Z-193383b new_version=20261202T150114Z-193383b verified=True swapped=True error=None
```

The monitor workflow's summary script gives `status=drift`, `alert=true` on the same report. The new model has
`as_of` 2026-12-02; the drift check against it reads `ok` with no KS flag, and its AUC check waits for the new
windows to close (2027-01-01 for the 30-day targets).

## Railway cron service

| Setting | Value |
|---|---|
| Service | `clinic-sim`, same repo, root directory `backend`, the API's `backend/Dockerfile` |
| Start command | `python -m app.sim.clinic daily` |
| Cron schedule | `40 5 * * *` (05:40 UTC, before the 06:17 UTC drift check). It writes the day before, never the day in progress (dates are the container's, UTC) |
| Variables | `DATABASE_URL_SYNC` and `DATABASE_URL` as references to the same Postgres the API uses, `ENVIRONMENT=production`, `CLINIC_SIM_ENABLED=true` |

The simulator refuses to write unless `CLINIC_SIM_ENABLED=true` when `ENVIRONMENT` is production or prod (any case), when `RAILWAY_ENVIRONMENT_NAME` is production, or when the database host is not this machine (localhost, 127.0.0.1, ::1). It opens two
connections (the lock and the work), inside the `DB_CONNECTION_RESERVE` of 10. Before the first scheduled run, run
`python -m app.sim.clinic catchup --dry-run` and then `python -m app.sim.clinic catchup` once from that service.
Sizes scale with the cohort: for production's 10,000 patients expect about 1.3 million dose reports and roughly
0.5 GB for the catch-up from 2026-08-22, then about 5 MB a day (about 1.7 GB a year) against the 5,000 MB volume
limit the storage check reports on. Those figures include per-row provenance: staging's 103-day catch-up for
10,000 patients wrote 1,336,192 `sim_rows` rows, 149 MB. With the `seeded-ids` form that part is no longer
written (measured above: 77,694 rows, 8.8 MB, for 30 days and 2,000 patients, down to nothing beyond the ledger),
so expect about 149 MB less for production's catch-up and about 1.4 MB a day less after it. Staging keeps its
149 MB of old-form rows; its new days add none.

What follows on production: the next drift check sees the drift, opens the drift issue and starts a retrain on the
simulated data through the existing path; the weekly retrain trains on it too. That changes the live model through
the existing, verified retrain, not through this change.
