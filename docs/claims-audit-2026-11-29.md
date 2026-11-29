# Claims audit, 2026-11-29

Every factual claim in README.md, SECURITY.md, `backend/.env.example`, `data/prescriptions/README.md` and docs/
(model card, cards, benchmark, rx, load, security, ops, metrics), and the code comments that make a privacy or
behaviour claim, checked against the code on `main` at f614a88, then rechecked after #73 and #74 merged (f875735):
the areas those PRs changed were read again, and the claims #74 added to the README are rows R97 to R105.
Line numbers marked "before" are those of f614a88. UI and visual claims are out of scope (the frontend
is being redone); so are edits to `frontend/` and `backend/app/ml/rx/`.

Verdicts: true (evidence given), false, outdated (was true, code moved on), unverifiable (cannot be checked from the
repo: a live Railway, Vercel or CI fact, an external figure, or a one-off measurement whose output is not
committed). False and outdated claims were fixed in the docs in this PR, code unchanged. Unverifiable ones were
either attributed to their source, softened, or left where they are dated operational records.

## Summary

| Document | Claims | True | False | Outdated | Unverifiable | Fixed here |
|---|---|---|---|---|---|---|
| README.md | 105 | 81 | 7 | 11 | 6 | all 18 false or outdated; 2 unverifiable softened |
| SECURITY.md | 14 | 13 | 0 | 1 | 0 | 1 |
| backend/.env.example | 5 | 2 | 2 | 1 | 0 | 3 |
| data/prescriptions/README.md | 4 | 3 | 0 | 1 | 0 | 1 |
| docs/model-card.md and docs/cards/ (11) | 201 | 164 | 10 | 9 | 18 | all 19; 6 unverifiable attributed or reworded |
| docs/rx/ (4 files) | 84 | 65 | 2 | 1 | 16 | all 3 |
| docs/load/load-stress-2026-11-28.md | 48 | 39 | 1 | 2 | 6 | 3; 3 unverifiable attributed |
| docs/benchmark/uci-diabetes.md | 39 | 38 | 0 | 0 | 1 | none needed |
| docs/security/review-2026-11-29.md | 53 | 46 | 3 | 0 | 4 | 3 |
| docs/ops/staging-and-backups.md | 32 | 20 | 0 | 0 | 12 | 1 softened |
| Code comments and strings | 7 | 0 | 3 | 4 | 0 | all 7, in a follow-up code PR (text only) |
| Total | 592 | 471 | 28 | 30 | 63 | all 51 false or outdated doc claims |

Privacy wording: no document or code comment says "HIPAA compliant". README.md, SECURITY.md and
`services/visibility.py` say HIPAA-aligned and "not a compliance claim". Two docstrings in
`backend/app/middleware/hipaa.py` said "HIPAA compliance" (C1, C2 below); a follow-up code PR reworded them to
HIPAA-aligned, not a compliance claim.

Commands: the README's local run was executed on a throwaway Postgres 16 with Python 3.12. It failed at the first
step on `main`, because `cp .env.example .env` put `NARRATIVE_PROVIDER` and `GROQ_MODEL` into `.env` and the
settings loader refuses unknown names (E1). After the `.env.example` fix every command ran:
`ingest_synthea --fallback --max-patients 600` (600 patients, 5,281 of 10,528 encounters rearranged),
`app.ml.train` (three targets saved, sha256 written), `assign_care_teams` (600 MRNs, 2,400 care-team rows),
`app.ml.report`, `app.ml.train --source memory --n 2000`, the bcrypt one-liner, `uvicorn app.main:app` (`/health`
200, models loaded; demo admin login, `/auth/me`, de-identified `/patients`, 403 on an approval), and
`python -m pytest -q` (915 passed, 32 skipped without Pillow and Tesseract; the one failure,
`test_default_database_urls_carry_no_password`, comes from the local `.env` and passes without it, as in CI) and the
Postgres-marked tests (25 passed). On macOS LightGBM also needs `libomp`; the README now says so. Nothing called
Railway, Vercel, Brevo or Groq.

## README.md

| # | Line (before) | Claim | Verdict | Evidence or fix |
|---|---|---|---|---|
| R1 | 8 | Caregiver demo accounts act; admin sees de-identified data by MRN, never approves or overrides; `DEMO_FULL_ROLE` default all; `DEMO_READ_ONLY` view-only | true | config.py:31-36; services/auth.py:98-101, 140-149; tests/test_security.py:71-96 |
| R2 | 10 | Stack: FastAPI, Postgres 16, scikit-learn, XGBoost, LightGBM, SHAP, Groq or Bedrock, Next.js 15 | true | backend/requirements.txt; frontend/package.json:12 (`next ^15.1.0`); ci.yml test-postgres uses postgres:16 |
| R3 | 16-35 | Architecture boxes are modules and arrows are calls | true | each named file exists in backend/app; ops routes main.py:808-838 |
| R4 | 32 | CI box: lint, test, narrative-eval | outdated | ci.yml also runs test-rx, test-postgres, test-frontend. Fixed: "lint, tests, narrative-eval" |
| R5 | 41-45 | Time split, logistic baseline next to XGBoost, LightGBM and ensemble, threshold on held-out data, sha256 refusal, SHAP on every prediction | true | ml/train.py:214-225, 234-246, 397-465; ml/artifacts.py:76-102; main.py:895-897 |
| R6 | 46 | Medication trust score and tiered reminders 15 min, 5 min, due, 10 min missed | true | services/reminders.py:2, 42-44, 91-94; services/trust_score.py |
| R7 | 47 | "the demo admin can approve; other demo accounts see the queue view-only" | false | The admin role has no `approve_recommendations` (auth.py:98-101) and demo caregivers act by default (test_security.py:90-96). Fixed |
| R8 | 48-49 | Audited routes: patient, search, stats, prediction, schedule, `/audit` | outdated | `PHI_PATHS` also covers `/approvals`, `/oversight`, `/prescriptions` (middleware/hipaa.py:16-17). Fixed, with the aggregated rows named |
| R9 | 57-64 | Seeding with `ingest_synthea --fallback`; planted rule inputs and weights; no archetype; seeded, idempotent | true | data/rearrange_outcomes.py:57-143, 180; tests/test_rearrange_outcomes.py:86, 194 |
| R10 | 65-67 | Index date = latest encounter minus 90 days; 17 features; three labels | true | ml/train.py:48-61, 87-102 |
| R11 | 68-72 | Live database: 10,000 patients from a 100K cohort, 5k/3k/2k blend, `as_of` 2026-08-21 | unverifiable | The run's metrics file is on the Railway volume, not in the repo; the README already names that source. Kept |
| R12 | 76-77 | Cohort split by enrolment date, 70/10/20 | true | ml/train.py:214-229 |
| R13 | 78-79 | Four candidates, ensemble averages log-odds | true | ml/train.py:234-250; ml/risk_model.py:52-57 |
| R14 | 80-81 | Best ROC-AUC on calibration slice; isotonic or sigmoid by CV Brier; skipped below 10 positives or negatives; F1 threshold | true | ml/train.py:340-368, 408-438; local run printed "need 10 of each" |
| R15 | 82 | Test slice read once: ROC-AUC, PR-AUC, precision, recall, F1, Brier, reliability, ECE | true | ml/train.py:443-454 |
| R16 | 84-89 | Train from Postgres, memory run, report commands | true | all three ran locally (see Commands) |
| R17 | 96-105 | Live model version and metrics table | unverifiable | Copied from the Railway volume file, which the README names. Kept |
| R18 | 107-108 | Uncalibrated target shown as a rank, not a percent | true | services/narratives.py:194-206; main.py:891-893 |
| R19 | 110-114 | 1,000-patient run 0.829 / 0.681 / 0.640; 9 to 32 positives; before rearrangement at chance | true | docs/metrics/postgres-1000-planted.json, postgres-1000-before.json |
| R20 | 116-119 | Memory sanity run 0.689 / 0.691 / 0.695, ECE 0.014 / 0.021 / 0.017 | true | docs/metrics/memory-sanity-20k.json |
| R21 | 121-122 | Fairness per archetype on the test slice | true | ml/train.py:306-327 |
| R22 | 126-143 | UCI benchmark: dataset, split by patient, numbers, commands | true | docs/benchmark/uci-diabetes.json; backend/scripts/uci_diabetes.py:46-72 |
| R23 | 147 | Deploy after CI (lint, test, narrative-eval) | outdated | deploy.yml:9-30 waits for the whole CI workflow. Fixed with the six jobs |
| R24 | 148-149 | Drift nightly against same-population baseline | true | monitor.yml:14; ml/drift.py; ml/train.py:554-556 |
| R25 | 149 | "Last run: status `ok`" | unverifiable | Only in a workflow job summary. Removed; points to the job summary |
| R26 | 150 | Retrain weekly and on drift | true | retrain.yml:12; monitor.yml:126-131 |
| R27 | 151 | Overrides "never training labels, until there are at least 200" | false | Reads as if they become labels at 200; they only become eligible (ml/feedback.py:8-12, 47-48). Fixed |
| R28 | 159-168 | Narrative layers: de-identification, Guardrails in and out, provider chain default groq, SHAP top 5, rules, cache key, caps, clinician gate | true | services/narratives.py:85, 114-160, 241; services/guardrails.py:18-69; services/narrative_checks.py:193-260 |
| R29 | 170-171 | Any "no" returns the template; `narrative_source` in the response | true | services/narratives.py:141-148 |
| R30 | 173-176 | CI eval on every PR: mock gate, seeded-bad suite must fail, Groq when the secret exists | true | ci.yml:160-212 |
| R31 | 178-181 | 2026-11-27 live Groq run 9/9, cost $0.0004 | unverifiable | A past CI run; the suite does have 9 cases (backend/evals/narratives.yaml). Dated, kept |
| R32 | 178-181 | App's Groq, Bedrock and Guardrails paths tested with stubs | true | tests/test_narratives.py; tests/test_groq_malformed.py |
| R33 | 185-190 | Prescription images: 4 classes, 60 in the full set, 15 committed, fixed seed | true | data/prescriptions (15 PNG, 15 manifest lines); app/data/prescriptions/generate.py:4-5 |
| R34 | 185-186 | Images are "for a later Amazon Nova image classification eval" | outdated | A local trained reader plus rules now serves `POST /prescriptions/classify`; Nova is a stub (ml/rx/classifier.py:7-9, 147-176; routers/prescriptions.py:1-15). Fixed with the route, roles, limit and audit fields |
| R35 | 194-197 | HIPAA-aligned design controls, not a compliance claim | true | wording; no "compliant" anywhere |
| R36 | 199-200 | Audit row fields: user, role, patient, time, IP; admin's own `/audit` reads logged | true | main.py:743-750; data/database_pg.py `audit_fields` |
| R37 | 199-200 | Audited route list | outdated | Same as R8. Fixed |
| R38 | 201-205 | Refusal outcomes and statuses, `access_<outcome>`, `/audit` reads carry `allowed` | true | middleware/hipaa.py:19, 33-39; data/audit_store.py:89-91 |
| R39 | 204-206 | Only route template, method, status; unmatched path stored as prefix | true | main.py:209-221; middleware/hipaa.py:26-30 |
| R40 | 206-207 | Tests fail if a route forgets its row or a refusal is not recorded | true | tests/test_audit_coverage.py |
| R41 | 207 | `/models/metrics` and `/hipaa/data-flow` return no patient data and are not logged | true | main.py:752-756, 768-784 (no `log_audit`) |
| R42 | 208-217 | Bounded trail table: 2xx one row; 429 one row per identity, method, route, minute; 4xx budget 30 then aggregated; 5xx one row | true | data/audit_store.py:1-18, 89-118; config.py:58 |
| R43 | 219-222 | Identity = account or client address; `details.aggregate`, `window_start`, `budget`; no patient id; audit view shows `count` | true | data/audit_store.py:42-43, 100-112; data/database_pg.py:740-751 |
| R44 | 222-226 | Upserts in the same transaction; budget table keyed by sha256; windows older than 5 minutes deleted | true | data/audit_store.py:31, 52-74, 98 |
| R45 | 226-227 | Postgres tests: concurrent upserts; 1,000 rate-limited requests make one row with count 1,000 | true | tests/test_audit_flood_pg.py:86-160; ran locally |
| R46 | 228 | De-identification before any LLM call; fixed list for insurance | true | services/narratives.py; main.py:294 (`Literal` insurance) |
| R47 | 229-231 | Visibility enforced server side on every patient route | true | services/visibility.py:117-133; main.py:427, 471, 485-724 |
| R48 | 235 | Physician permissions | outdated | Also `classify_prescriptions` (auth.py:102-106). Fixed |
| R49 | 236 | Nurse row | true | auth.py:107-108; visibility.py:73 |
| R50 | 237 | Pharmacist sees "MRN, name, age, medications, adherence, refills" | false | Also date of birth, gender, insurance, archetype (visibility.py:74-75); also `classify_prescriptions`. Fixed |
| R51 | 238 | Coordinator sees "MRN, name, contact (address, email), upcoming visits" | false | Also date of birth, age, gender, insurance and phone (visibility.py:76-77, FIELD_GROUPS). Fixed |
| R52 | 239 | Admin sees "MRN, age, gender, insurance, archetype, risk probabilities" | false | Also race, ethnicity, BMI, smoker, SDOH count and factors (`social` group, visibility.py:78-79); confirmed on a local `/patients` call. Fixed |
| R53 | 239 | Admin permissions `flag_decisions`, `view_audit` | outdated | Also `invite_staff` (auth.py:99-101). Fixed |
| R54 | 239 | Admin never approves, rejects or overrides | true | auth.py:98-101; local POST to an approval route returned 403 |
| R55 | 240 | Patient sees "own medications, adherence, upcoming visits" | outdated | Own record also returns MRN, name, contact, age, gender, insurance (visibility.py:80-81). Fixed |
| R56 | 242-245 | Care teams from a seeded hash; script idempotent, creates no patient data | true | data/assign_care_teams.py:1-17; ran locally |
| R57 | 244-246 | Out-of-scope patient gets 403 like a missing one, logged as `access_denied`; allowlist by field group; `/auth/me` returns policy | true | visibility.py:110-133, 164-181; main.py:275-283; ran locally |
| R58 | 250-254 | Refill flag and visit-date routes, both audit-logged, note never in the audit row; `/schedule/care-team` redacted | true | routers/portal.py:35-70 |
| R59 | 255-260 | Admin is de-identified: MRN only in lists, search, detail, predictions, approval queue, audit view; no UUID, name, DOB, address, phone, email, notes or SHAP; MRN-only search | true | visibility.py:68, 98-105, 171-209; main.py:684-695; routers/approvals.py; local `/patients` showed `mrn`, no `patient_id` |
| R60 | 260 | Patient login shows as `patient <MRN>` in the audit view; fixed `details` keys | true | data/database_pg.py:740-756 |
| R61 | 261-263 | Email visible to care team, coordinator and patient, never admin or pharmacist; demo emails on `example.test` | true | visibility.py FIELD_GROUPS `contact`; data/assign_care_teams.py:12-13 |
| R62 | 264-265 | "Every write route needs an action permission" | false | `PUT /notifications/preferences` is patient-only with no permission (routers/notifications_ops.py:88, 106); the token routes have none by design. Fixed to staff write routes plus the named exceptions |
| R63 | 265-266 | Demo accounts act with full role when in `DEMO_FULL_ROLE`; `DEMO_READ_ONLY` view-only | true | auth.py:140-149 |
| R64 | 267 | JWT on every patient endpoint; CORS credentials only for `FRONTEND_URL`; generic error bodies | true | main.py:183-193, 244-249 |
| R65 | 275-281 | Invites: admin only, four roles, sha256 token, 48 hours, audit row with email pseudonym, invite id, role | true | services/staff_invites.py:1-16, 47, 154-156; routers/staff_invites.py:74, 127 |
| R66 | 282-288 | Masked email list, revoke, accept with 12+ character password, `staff_accounts` row | true | services/staff_invites.py:63-66; tests/test_staff_invites.py |
| R67 | 289-291 | Staff lookup before patient lookup; only four roles log in | true | services/auth.py:174-214 |
| R68 | 293-298 | Same answer for existing or new address; console provider returns link; `STAFF_INVITE_URL` default | true | routers/staff_invites.py:60; security review L-3 |
| R69 | 304-309 | Every route except `/health` limited; 429 body and `Retry-After`; per account after auth | true | services/rate_limit.py:1-73; main.py:252; tests/test_rate_limits.py:158 |
| R70 | 311-323 | Per-route limits table | outdated | `POST /prescriptions/classify` (20/minute, routers/prescriptions.py:81) was missing; every other row matches the decorators. Fixed |
| R71 | 325-326 | Rate-limit test sends one request past each budget; fails on a new unlimited route | true | tests/test_rate_limits.py:147-166 |
| R72 | 330-332 | `RATE_LIMIT_STORAGE_URI`, `RATELIMIT_ENABLED`, `RATE_LIMIT_TRUSTED_PROXIES` behaviour and defaults | true | services/rate_limit.py:38-51, 76-85; config.py:43-45 |
| R73 | 343-356 | Run locally commands | false | `cp .env.example .env` made every command fail (E1). Fixed in `.env.example`; libomp note added; all commands then ran |
| R74 | 358-364 | 11 demo logins, off in production unless `DEMO_LOGINS=true`, real accounts as bcrypt hashes | true | config.py:29-36; services/auth.py:58-93 |
| R75 | 366-368 | bcrypt hash one-liner | true | ran locally |
| R76 | 373-390 | `/ops/drift` output, PSI bands, `DRIFT_MAX_PATIENTS` 20,000, storage section and `DB_VOLUME_LIMIT_MB` 5000 | true | main.py:787-806; ml/drift.py; config.py:52-54 |
| R77 | 392-395 | monitor.yml nightly, `drift` and `storage` issues, retrain on drift only | true | monitor.yml:14, 101-131 |
| R78 | 399-406 | Retrain: 202, 409, hash-verified swap, rollback, `retrain-status.json`, pinned version not swapped | true | ml/retrain.py:10, 28; tests/test_ops.py |
| R79 | 408-412 | Overrides eligible at 200, not labels | true | ml/feedback.py:8-21 |
| R80 | 414-418 | retrain.yml weekly; ops token constant time; 503 without it | true | retrain.yml:12; config.py:49; services/auth.py `require_ops_token` |
| R81 | 422-423 | "on Railway, `smtp` with Brevo's SMTP relay" | outdated | The README's own email table and the Brevo sender (services/email_sender.py:220-276) use the HTTPS API because Railway blocks SMTP. Fixed |
| R82 | 425-429 | Password reset: 202 same body, 30-minute single-use link, 12 to 72 bytes, demo logins never resettable | true | services/onboarding.py:38; services/password_reset.py:24, 58-60 |
| R83 | 430-434 | Data sufficiency: `insufficient_data` with a reason | true | ml/sufficiency.py:34-50; tests/test_data_sufficiency.py |
| R84 | 435-438 | Visit reminder 24 hours before; dose reminders within 45 minutes, off by default | true | services/notifications.py:11, 43-45 |
| R85 | 439-440 | Reserved and demo domains never mailed | outdated | The list misses `*.local` (services/notifications.py:51-52). Fixed |
| R86 | 441-442 | notify.yml every 15 minutes; `notification_log` unique on kind, ref_id, window_key | true | notify.yml:12; data/models_notifications.py:57 |
| R87 | 444-450 | Notification variables and defaults | true | services/notifications.py:42, 46, 66-77, 346-357; routers/password_reset.py:62 |
| R88 | 446 | Brevo's free plan allows 300 emails a day | unverifiable | Vendor plan, outside the repo. Kept as stated |
| R89 | 454-455 | Dockerfile starts `uvicorn app.main:app`; `app.main_pg:app` alias | true | backend/Dockerfile (CMD); app/main_pg.py:1-5 |
| R90 | 464-473 | deploy.yml and deploy-frontend.yml steps, pinned Vercel CLI, 10-minute poll, one frontend deploy at a time | true | deploy.yml:11-100; deploy-frontend.yml:14-95 |
| R91 | 476-487 | Workflow secrets and variables; skip with a notice | true | headers of each workflow file |
| R92 | 497-514 | Two pools, defaults 20/10 and 5/5, reserve 10, startup cap | true | config.py:17-22; data/database_pg.py:74-130; tests/test_db_pools.py |
| R93 | 506-509 | Load test: 84 to 140 rps and p95 3.2 s to 1.05 s with 40 + 20 | true | docs/load/runs-2026-11-28/a-main-logins.json, c-fix1-pool60.json |
| R94 | 541 | "Brevo API (live now)" | unverifiable | Production settings are not in the repo. Softened to "Brevo API (for Railway)" |
| R95 | 545-548 | Missing email variable: logged, onboarding answers 503 | true | routers/onboarding.py:4, 55, 136 |
| R96 | 554-569 | Code map headers and flowchart comments checked by a test | true | tests/test_cards.py:22-40 |
| R97 | 268-270 (after #74) | Staff and sign-up tokens carry `token_version`, refused after a reset; demo token refused once demo logins are off | true | services/auth.py `create_token`, `check_token_current`; test `test_password_reset_and_demo_switch_end_older_tokens` |
| R98 | 270 (after #74) | A 422 on `/auth`, `/onboarding`, `/staff/invites` names the field and rule, never the value | true | main.py:253-258 (drops `input` and `ctx`) |
| R99 | 271-273 (after #74) | Frontend security headers: CSP, `X-Frame-Options`, `nosniff`, `Referrer-Policy` | true | frontend/next.config.js:1-34 |
| R100 | 281-284 (after #74) | Only a real admin creates or revokes invites; the demo admin lists them and gets 403 on create and revoke | true | routers/staff_invites.py:4, 17-18, 82-88, 137, 195 |
| R101 | 289-290 (after #74) | Invite audit row: pseudonym, invite id, role, MRN count, `same_team`; the audit view shows all but the pseudonym | true | data/database_pg.py:756-757 (`AUDIT_DETAIL_KEYS`) |
| R102 | 323 (after #74) | 5 failed sign-ins per username in 5 minutes refuse the name; not demo logins; in-process | true | services/auth.py `LoginFailures` (limit 5, 5 minutes, demo names skipped); main.py:283-290 |
| R103 | 325 (after #74) | `POST /onboarding/verify` and the older `GET`, 5/minute per address | true | routers/onboarding.py:155, 161 |
| R104 | 438-439, 466-469 (after #74) | Reset increments `token_version`; `RAILWAY_ENVIRONMENT_NAME=production` counts as production; `EMAIL_PROVIDER` required in production | true | config.py `_production_on_railway`; services/email_sender.py:282-290 |
| R105 | 553 (after #74) | Console is the default only outside production; an unset provider in production turns sign-up, invites and reset off | true | services/email_sender.py:282-290; routers/onboarding.py:55 |

## SECURITY.md

| # | Line | Claim | Verdict | Evidence or fix |
|---|---|---|---|---|
| S1 | 3 | Portfolio demo on synthetic data, not a covered system | true | data sources are generated or public de-identified |
| S2 | 14 | #11: demo logins off in production unless `DEMO_LOGINS=true`; real accounts bcrypt | true | services/auth.py:58-93 |
| S3 | 15 | #12: static test fails if a PHI route forgets `log_audit` | true | tests/test_audit_coverage.py |
| S4 | 16 | `sort_by` allowlist, 400 otherwise | true | main.py `list_patients`; tests/test_security.py:121 |
| S5 | 17 | Insurance fixed list before any prompt | true | main.py:294; tests/test_security.py:135 |
| S6 | 18 | Generic error bodies | true | main.py:244-249; tests/test_security.py:151 |
| S7 | 19 | CORS only `FRONTEND_URL` | true | main.py:183-193; tests/test_security.py:164 |
| S8 | 23 | "Demo accounts are view-only for actions: no approvals, overrides, patient creation or audit-log reads" | outdated | Since PC-R1 every demo account acts by default and the demo admin reads the audit log (config.py:35-36; auth.py `_restricted`). Fixed, keeping the #14 history and adding that the demo admin never creates or revokes invites (#74, routers/staff_invites.py:82-88) |
| S9 | 24 | Model pickles loaded only on sha256 match | true | ml/artifacts.py:76-102 |
| S10 | 25 | Narratives: SHAP check, rules, Guardrails when configured, else template | true | services/narratives.py:114-160 |
| S11 | 26 | Least-privilege AWS policy template | true | infra/aws/ |
| S12 | 30-36 | Open items: JWT in localStorage, in-process caps, no encryption at rest from the repo, manifest not signed, HIPAA-aligned not a compliance claim | true | frontend/lib/api.ts (token storage); services/guardrails.py; ml/artifacts.py |
| S13 | 38-42 | Review of 2026-11-29: four medium findings fixed | true | tests/test_security_review_2026_11_29.py |
| S14 | 31-32 | Rate limits per worker unless a Redis URI is set | true | services/rate_limit.py:13-15 |

## backend/.env.example

| # | Claim | Verdict | Evidence or fix |
|---|---|---|---|
| E1 | `NARRATIVE_PROVIDER=groq` and `GROQ_MODEL=...` set in the file copied to `.env` | false | `Settings` has no such fields and pydantic-settings rejects extras from `.env` ("Extra inputs are not permitted"), so every README command stopped; the code reads them with `os.getenv` from the process environment. Fixed: commented out with the reason; `GROQ_API_KEY` left empty so a local run makes no Groq call |
| E2 | `HIPAA_AUDIT_ENABLED=true`, `SESSION_TIMEOUT_MINUTES=30` under a "HIPAA" heading | false | Both are Settings fields that no code reads (config.py:55, 59): auditing cannot be turned off and a session lasts as long as its JWT. Fixed: removed from the active lines, with a note |
| E3 | "see README 'Demo Logins'" | outdated | No such section; it is "Run locally". Fixed, and `DEMO_FULL_ROLE` / `DEMO_READ_ONLY` described |
| E4 | Pool comments: production 40/20 and 5/5; startup caps overflows | true | config.py:14-22; data/database_pg.py:74-130 |
| E5 | `AUDIT_REFUSAL_BUDGET_PER_MINUTE=30` | true | config.py:56-58 |

## data/prescriptions/README.md

| # | Claim | Verdict | Evidence or fix |
|---|---|---|---|
| P1 | Synthetic banner, no real identifiers, `SYN-` ids | true | app/data/prescriptions/render.py, spec.py |
| P2 | 60 images in the full set, 15 committed (7.9 MB) | true | 15 PNG and 15 manifest lines; `du` 7.9 MB |
| P3 | Classes and rules against reference date 2026-11-01 | true | app/data/prescriptions/spec.py:19-45 |
| P4 | "Built for a later Amazon Nova image classification and extraction eval" | outdated | The local reader and rules classifier and its evals use them; Nova is not wired (ml/rx/classifier.py:7-9). Fixed |

## docs/model-card.md and docs/cards/

201 claims: 164 true, 10 false, 9 outdated, 18 unverifiable. Every false and outdated one is fixed.

| Doc:line (before) | Claim | Verdict | Fix |
|---|---|---|---|
| model-card:26 | Every encounter gets a "uniformly random type" | false | ingest_synthea.py:306, 316 draw from a fixed list with office visits about half the time and no inpatient type. Reworded |
| model-card:42-44 | "the most serious types go to the highest keys" | false | A second, independent seeded key orders the acute rows (rearrange_outcomes.py:114, 123). Reworded |
| model-card:57 | Logistic baseline is "class-balanced" | false | Unweighted (train.py:237-240; test_training.py:192); the trees use `scale_pos_weight`. Fixed |
| model-card:155 | Deploy after CI (lint, test, narrative-eval) | outdated | Fixed with the six CI jobs |
| model-card:156 | "Last run: status `ok`" | unverifiable | Replaced by where the result is written |
| model-card:158 | Overrides "never training labels, until there are at least 200" | false | Fixed as in README R27 |
| model-card:18, 64-72, 170 | Live model facts and table | unverifiable | Attributed to the Railway volume file, "in that run" |
| model-card:46-47 | 83% vs 5% acute by risk fifth | unverifiable | Marked as measured once and not stored; the test's actual check stated |
| calibration:39 | Calibration never changes AUC | false | Isotonic is a step function and can tie scores; sigmoid cannot. Fixed |
| narrative-chain:44 | Scheduling only through `/schedule/{id}/action` | outdated | Also `/approvals/{id}/decision` (routers/approvals.py:149). Fixed |
| narrative-chain:45 | "live Groq and Bedrock are unverified" | outdated | CI's narrative-eval runs a live Groq gate when the secret is set (ci.yml:199-212). Fixed |
| planted-risk:28 | Before: ROC-AUC near 0.5 and F1 near 0 | unverifiable | F1 was 0.07 / 0.25 / 0.09 in postgres-1000-before.json. Replaced with the recorded AUCs and a link |
| rbac-demo:1, 14-15 | Only the demo admin acts; other demo accounts view-only | false | Every demo account acts by default (config.py:35-36; test_security.py:90-96). Fixed |
| rbac-demo:9 | Question about stopping the demo admin approving or reading the audit log | outdated | The admin role cannot approve at all; reworded |
| rbac-demo:30, 32 | Slips history | outdated | Relabelled as history, superseded by PC-R1 |
| rbac-demo:44 | `DEMO_DENIED` has five actions | outdated | It has eleven (auth.py:129-131). Fixed |
| rbac-demo:45 | Forged `demo: false` blocked by the user table | outdated | Only while a restriction applies; by default the claim is already false. Fixed |
| rearrange-outcomes:29 | Types "drawn uniformly" | false | As model-card:26. Fixed |
| rearrange-outcomes:41 | 83% vs 5% | unverifiable | As model-card:46-47 |
| shap-check:31 | Only verbs count as a direction | outdated | Phrases such as "more likely" and "higher risk" count too (narrative_checks.py:65-72). Fixed |
| visibility:36 | "any of the 10,000 patients" | unverifiable | The live database size; reworded to "any patient in the database" |
| visibility:49 | Admin field list | false | Missing the `social` group. Fixed, with the HIPAA-aligned note |
| visibility:50 | Pharmacist sees "medications, adherence and refills only" | false | Also MRN, name, DOB, basic fields, archetype. Fixed |

Kept as unverifiable history (each a "Before:" line under Slips, checkable in git history, not in the code):
calibration:29, narrative-chain:33, shap-check:30 and :34 (date of the first live Groq run), time-split:27,
train-target:28, verified-artifact:30, yes-streak:28.

True claims (164), with evidence: model-card 3-4, 10-12, 19-22, 27-45, 50-60, 64, 76-88, 97-139 (benchmark numbers
against uci-diabetes.json), 149-173; each card's code and test pointers (lines 3-5), flowcharts against the carded
function (`# STEP` / `# DECISION` comments, enforced by tests/test_cards.py), and the interviewer tables. Key
references: ml/train.py:48-61, 214-257, 340-465, 551-556; ml/artifacts.py:43-154; ml/risk_model.py:4-5, 52-97;
data/rearrange_outcomes.py:57-215; services/narratives.py:33-35, 114-241; services/guardrails.py:18-69;
services/narrative_checks.py:53, 146-260; services/auth.py:98-101, 126-157, 231-240, 280-295;
services/visibility.py:41-218; services/trust_score.py:23-115; main.py:131-145, 427-724, 891-900.

## docs/rx/

84 claims: 65 true, 2 false, 1 outdated, 16 unverifiable.

| Doc:line | Claim | Verdict | Fix |
|---|---|---|---|
| rules.md:34-35 | Drug name fuzzy match "cutoff 0.75" | false | 0.5 on the Rx line, 0.75 elsewhere (ml/rx/extract.py:145-160). Fixed |
| reader.md:31 (after #73) | Abstain threshold "chosen on validation" | outdated | `reader_calibration.json` meta: "kept at 0.55 (validation macro F1 would pick 0.95)". Fixed |
| eval-trained.md:5 | Regenerate with `evaluate_trained --use-committed --report ...` | false | Without `--baseline` and `--previous` the two comparison sections are left out (ml/rx/evaluate_trained.py:329-330). Fixed in the doc; the sentence is generated at evaluate_trained.py:236, so C7 lists the generator |

Unverifiable, left as dated development records: reader.md 37-42, 57-59, 72-98, 109, 117-128, 142-143 (validation
runs whose outputs are not committed); eval-rules-only.md 5 (Python patch version), 31-60, 70-72; eval-trained.md 5,
13-29 ("before" column from PR #62), 94-125, 139-144, 149.

True claims (65): rules.md 3-91 against ml/rx/dataset.py, extract.py, rules.py, evaluate.py, spec.py and ci.yml:24-53;
reader.md against ml/rx/reader.py:28-612, train_reader.py:28-229 and the committed `reader_model.npz` metadata;
eval tables against their confusion matrices and `reader_calibration.json`; the accuracy gate
(tests/test_rx_reader.py:17-24, 120-136).

## docs/load/load-stress-2026-11-28.md

48 claims: 39 true, 1 false, 2 outdated, 6 unverifiable.

| Line | Claim | Verdict | Fix |
|---|---|---|---|
| 14 | Throughput flat at 75 to 90 | false | r1-unlimited.json has a 69.3 step (the doc's own table shows 69). Fixed |
| 18-19 | None idle in transaction once load stops | unverifiable | The JSON ends in the recovery step (3 idle in transaction). Reworded to the recorded 52 to 5 and a hand check |
| 21-22 | Every refused request "still writes" an audit row | outdated | Since f0f6d29 429s are aggregated (data/audit_store.py:89-95). Fixed, past tense for the runs |
| 33 | `RATE_LIMIT_TRUSTED_PROXIES=1` "as in production" | unverifiable | Production settings are not in the repo. Now "the value the README recommends for Railway" |
| 116 | Load average 30 | unverifiable | Not in r1's JSON. Marked as read by hand |
| 131-132 | One `access_rate_limited` row per refusal, 12,103 rows | outdated | As line 21-22; the count is from the database, not the JSON. Fixed |

Left as recorded: 12 (old code fails both tests), 30-31 (host and Postgres version), 163 (production audit rows).
True claims (39) checked against the committed run JSON in docs/load/runs-2026-11-28/ and backend/load/loadtest.py.

## docs/benchmark/uci-diabetes.md

39 claims: 38 true, 1 unverifiable (published ranges from other papers, lines 300-303; the range used in code is
`PUBLISHED_RANGE`, ml/benchmark/report.py:114). Headline and sampled table numbers match uci-diabetes.json; commands
match backend/scripts/uci_diabetes.py; the checksum refusal is tested (tests/test_benchmark_uci.py).

## docs/security/review-2026-11-29.md

53 claims: 46 true, 3 false, 4 unverifiable. Rechecked after #74, which marked L-1 to L-10 fixed.

| Line | Claim | Verdict | Fix |
|---|---|---|---|
| 137-138 (L-1) | Old demo tokens keep their role after `DEMO_LOGINS=false` or `DEMO_READ_ONLY=true` | false | Only `DEMO_LOGINS=false` does: with read-only on and logins on, the name is still in `USERS` and the token is restricted (auth.py:140-157). Fixed |
| 234 | 3 id routes in routers/approvals.py call an authorize helper | false | 2 do; `/oversight/{rec_id}/flag` is admin-only and checks existence (routers/approvals.py:190-201). Fixed |
| 291-293 (after #74) | "every write route has both a role list ... and a `permission`" | false | `PUT /notifications/preferences` is role-only (routers/notifications_ops.py:88, 106-108); token routes have no role. Fixed |

Unverifiable process records, kept: 8-9 (nothing run against the live site), 59-62 (timing table), 262-264 (uvicorn
method check), 270-271 (history secret scan; a scan of the current tree is clean). SR-1 to SR-4 fixes and tests
verified in tests/test_security_review_2026_11_29.py; L-2 to L-10 still describe main.

## docs/ops/staging-and-backups.md

32 claims: 20 true, 12 unverifiable (Railway project, volume and URL names, drill timings, CLI and pg_dump
versions, production variables: operational records of manual steps). One softened: line 62 implied production
sets `RATE_LIMIT_TRUSTED_PROXIES`, which the repo cannot show (security review L-7). True: 27 tables, variable
names, `ENVIRONMENT` behaviour, `railway up` from the repo root, `--model-dir`, the 5,000 MB volume default.

## Code comments and strings (fixed in a follow-up code PR)

These are in code, so this docs-only PR listed them; a follow-up PR fixed each one. Comments, docstrings and
display strings only, no logic change.

| # | Where | Claim | Verdict | Suggested change | Done |
|---|---|---|---|---|---|
| C1 | backend/app/middleware/hipaa.py:1 | "HIPAA compliance middleware ... logs all PHI access, enforces data flow rules" | false | "HIPAA-aligned audit logging (a design control, not a compliance claim): logs patient-data requests by route template and sets security headers". It enforces no data-flow rule; the audit rows come from the routes and `audit_refused_phi_access` in main.py | [x] reworded as suggested, plus where the audit rows come from |
| C2 | backend/app/middleware/hipaa.py:43 | "Logs every request that touches patient data for HIPAA compliance" | false | Same wording fix | [x] HIPAA-aligned design control, not a compliance claim |
| C3 | backend/app/main.py:800 (`/hipaa/data-flow` step 3) | "the admin sees pseudonymous tokens, never names" | outdated | The admin sees MRNs (services/visibility.py:68, 78-79) | [x] "the admin sees MRNs, never names" |
| C4 | backend/app/main.py:805 (step 8) | "All actions persisted to audit_log with patient_id_accessed" | false | Aggregated refusal rows and admin oversight flags carry no patient id (data/audit_store.py:100-112; routers/approvals.py:201) | [x] names the aggregated refusal rows and oversight flags that carry no patient id |
| C5 | backend/app/services/auth.py:215-219 | `is_demo_user`: restricted "if read-only is on" and the name is demo | outdated | Also restricted when the account is not in `DEMO_FULL_ROLE` (`_restricted`, auth.py:140-149) | [x] docstring names `DEMO_FULL_ROLE` and `_restricted` |
| C6 | backend/app/config.py:55, 59 | `hipaa_audit_enabled`, `session_timeout_minutes` settings | outdated | Not read anywhere; remove or wire up | [x] kept (removing them would stop existing .env files loading); each now has a comment saying no code reads it |
| C7 | backend/app/ml/rx/evaluate_trained.py:236 | Regenerate command in the generated report | outdated | Add `--baseline` and `--previous`, as the doc now says (`ml/rx/` is out of scope here) | [x] regenerate line now carries `--baseline` and `--previous`, as docs/rx/eval-trained.md says |

## Noticed in passing (not claim errors)

- `/onboarding/start` returns the service's own 429 before its audit call (routers/onboarding.py:132-135), and
  `/onboarding` is not in `PHI_PATHS`, so a rate-limited sign-up start leaves no audit row.
- The `PHI_ACCESS` log line uses `request.client.host` (the proxy behind Railway), not `client_ip()`
  (middleware/hipaa.py:50).
- tests/test_security_review_2026_11_29.py `test_password_reset_gets_the_client_address` resets
  `set_credential_store(None)` in its `finally`, not `set_password_reset_service(None)`, so its fake service can
  outlive the test.
