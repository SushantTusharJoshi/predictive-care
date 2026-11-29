# Load and stress test, 2026-11-28

Harness: [backend/load/loadtest.py](../../backend/load/loadtest.py) (asyncio + httpx, not run in CI). Raw results
for every run below: [runs-2026-11-28/](runs-2026-11-28/).

## Summary

- First bottleneck: `POST /auth/login` checked the bcrypt hash (about 0.2 s of CPU) on the event loop, so every login
  stalled every request in flight. With logins at 4% of requests the API served 75 requests per second instead of
  160, and `/health` (no I/O) waited 180 ms at p95 with only 5 users. Fixed: the route runs `authenticate` in a
  worker thread. Same load afterwards: 157 requests per second, `/health` p95 25 ms. Regression test:
  [tests/test_login_event_loop.py](../../backend/tests/test_login_event_loop.py) (both tests fail on the old code).
- Local breaking point (rate limits off, one uvicorn process as in the Procfile, 1,000-patient cohort): before the
  fix, p95 crossed 2 s at 80 users (2.6 s at 90 requests per second; throughput flat at 69 to 90 from 5 users up).
  After the fix, the database pool is next: at 80 users all 30 connections (`DB_POOL_SIZE` 20 + `DB_MAX_OVERFLOW` 10)
  were checked out and p95 was 3.2 s. With a 60-connection pool, 80 users ran at 140 requests per second with p95
  1.05 s, and the limit moved to 160 users (p95 2.7 to 4.7 s).
- No 5xx in any run, no connection leak: connections go back to the pool after each step; in the recovery step
  "idle in transaction" fell from 52 to 5 (the state after the load stopped was checked by hand and is not in the
  run JSON).
- Rate limits: traffic spread over the demo accounts at a human pace got no 429 at all. Deliberate over-budget
  traffic got 429s and no errors; the limiter keeps budgets, but in these runs every refused patient-data request
  also wrote its own audit row, so it did not shed database load (see Rate limits). Since commit f0f6d29 a 429 adds
  one to an aggregated audit row per identity, method, route template and minute instead, still one database write
  each.
- Production, capped at 20 requests per second for 5 minutes, read-only: 3,126 requests, 0 errors, 7 429s (all in
  the 20 per second step, on accounts past their own per-route budget), p95 0.49 to 0.79 s; the guard never tripped.

## Setup (local)

| Item | Value |
|---|---|
| Host | Apple silicon laptop, 14 cores, 24 GB. Shared: another workload used up to 11 cores during some runs (load average 4.7 to 15 during the steps, recorded per step as `load1`), so A/B pairs were run back to back |
| Database | Postgres 16.14, throwaway cluster in the scratchpad on a private port, `max_connections=200`; stopped and deleted afterwards |
| Data | `python -m app.data.ingest_synthea --fallback --max-patients 1000`, `python -m app.ml.train`, `python -m app.data.assign_care_teams`, `python -m app.data.seed_recommendations` (250 pending recommendations) |
| API | `uvicorn app.main:app` (Procfile), one process, `RATE_LIMIT_TRUSTED_PROXIES=1`, the value the README recommends for Railway; the harness plays the edge proxy and gives each virtual user its own `X-Forwarded-For` address |
| Unlimited runs | `RATELIMIT_ENABLED=false` (slowapi reads it from the environment and turns every limit off) |
| Steps | Closed loop, no think time, 25 to 30 s per step; stop when p95 > 2 s or errors > 1% |

Mix: each virtual user is one demo account (round robin over all 11), and draws from what that role's pages call.
Physicians: patient list, patient detail (predictions with SHAP), `POST /predict` (SHAP), SHAP narrative, similar
patients, approvals queue. Nurses: list, detail, approvals queue, reminders. Coordinator: list, `/schedule/care-team`,
approvals queue, detail. Pharmacists: list, detail, `/pharmacy/inventory`. Admin: list with model risk, `/oversight`,
`/stats`. Patients: `/patients/me`, `/notifications/preferences`. Every user's 25th iteration is a login. A
separate probe calls `/health` 4 times a second: it does no I/O, so its latency is the event loop's own delay.

Outcomes are counted apart: ok, 429, other 4xx, 5xx, transport. Error rate = 5xx + transport + other 4xx; a 429 is
never an error.

## Local results

### Ramp, before and after the login fix (rate limits off)

| Run | Users | Req/s | p50 ms | p95 ms | p99 ms | /health p95 ms | Errors | API CPU % | DB conns |
|---|---|---|---|---|---|---|---|---|---|
| main | 5 | 75 | 25 | 233 | 411 | 175 | 0 | 174 | 8 |
| main | 10 | 80 | 61 | 407 | 584 | 200 | 0 | 172 | 19 |
| main | 20 | 69 | 228 | 803 | 1,333 | 319 | 0 | 131 | 29 |
| main | 40 | 75 | 362 | 1,548 | 2,461 | 518 | 0 | 136 | 32 |
| main | 80 | 90 | 591 | 2,631 | 4,361 | 404 | 0 | 165 | 32 |
| main, no logins in the mix | 5 | 160 | 22 | 91 | 125 | 45 | 0 | 195 | 22 |
| main, no logins in the mix | 20 | 151 | 115 | 257 | 492 | 95 | 0 | 194 | 31 |
| fix | 5 | 157 | 19 | 115 | 205 | 25 | 0 | 308 | 8 |
| fix | 20 | 158 | 109 | 255 | 439 | 79 | 0 | 308 | 30 |
| fix | 80 | 84 | 570 | 3,191 | 5,280 | 558 | 0 | 155 | 32 |
| fix, pool 40 + 20 | 40 | 158 | 230 | 454 | 818 | 115 | 0 | 295 | 45 |
| fix, pool 40 + 20 | 80 | 139 to 140 | 484 | 1,053 to 1,092 | 1,917 | 175 | 0 | 263 | 62 to 64 |
| fix, pool 40 + 20 | 160 | 107 to 158 | 736 to 973 | 2,690 to 4,661 | 4,024 to 6,350 | 145 to 1,592 | 3.9% transport | 170 to 220 | 62 |
| fix, pool 40 + 20, 2 workers | 80 | 159 | 340 | 1,528 | 2,652 | 1,020 | 1 transport | n/a | 97 |
| fix, pool 40 + 20, 2 workers | 160 | 135 | 683 | 4,041 | 5,717 | 2,941 | 0 | n/a | 120 |

"API CPU" is the uvicorn process (above 100% means threads: bcrypt after the fix, and XGBoost/LightGBM). DB conns
is the most seen in `pg_stat_activity` for the database, including one for the sampler. API memory stayed between
237 and 293 MB in every run.

Per route at 20 users after the fix (rate limits off), the raw capacity of the rate-limited routes:

| Route | Sent | p50 ms | p95 ms | p99 ms |
|---|---|---|---|---|
| `GET /patients` (caregiver) | 944 | 71 | 142 | 155 |
| `GET /patients` (admin, with model risk for 50 rows) | 70 | 453 | 542 | 549 |
| `GET /patients/{id}` (physician: predictions and SHAP) | 879 | 154 | 251 | 277 |
| `POST /predict/{id}` (SHAP) | 67 | 108 | 176 | 184 |
| `GET /patients/{id}/shap-narrative/{type}` | 55 | 143 | 202 | 237 |
| `GET /patients/{id}/similar` | 55 | 249 | 298 | 325 |
| `GET /approvals/queue` | 371 | 68 | 142 | 159 |
| `GET /oversight` | 52 | 195 | 257 | 272 |
| `GET /schedule/care-team` | 139 | 113 | 177 | 189 |
| `GET /pharmacy/inventory` | 243 | 64 | 128 | 139 |
| `GET /patients/me` | 445 | 157 | 220 | 234 |
| `GET /notifications/preferences` | 196 | 86 | 161 | 170 |
| `GET /stats` | 70 | 67 | 135 | 148 |
| `POST /auth/login` | 151 | 254 | 317 | 325 |

### Bottlenecks, in the order they appear

1. Login on the event loop (fixed). bcrypt is CPU work in C; called from the async route it held the event loop
   for its whole duration. Evidence: the "no logins" rows (same code, same users) doubled the throughput, and the
   `/health` probe, which does no I/O, waited as long as a login. `asyncio.to_thread` moves it (and the staff and
   sign-up account lookups, which are synchronous database reads) to the default thread pool; the `bcrypt` library
   releases the GIL, so other requests run meanwhile.
2. Database pool. Each request opens two or three short sessions (its reads, then its audit row). Under load a
   session waits for the busy event loop while it holds its connection and an open transaction (up to 53 connections
   "idle in transaction" at 80 users), so the 30-connection default runs out near 40 to 80 users. Raising the pool
   to 40 + 20 took 80 users from 84 to 140 requests per second and p95 from 3.2 s to 1.05 s.
3. One CPU core for the event loop. After the two above, the uvicorn process ran at 260 to 310% (event loop at one
   core plus model threads). SHAP and the batched admin-list predictions run on the event loop too, but at 20 to 30 ms
   per call they were not the first limit here. Two uvicorn workers did not add capacity on this shared host (159
   requests per second at 80 users against 140 with one, p95 worse and `/health` uneven).
4. At 160 users the client opened 160 connections at once and 3.9% failed with `ConnectError`: macOS caps the listen
   backlog at 128 (`kern.ipc.somaxconn`). The server logged no error. This is a property of the test host, not the
   API (Linux defaults to 4096).

### Recovery

After the post-fix ramp to 160 users, 5 users again for 25 s: 153 requests per second, p95 145 ms, `/health` p95 48 ms
(the first 5-user step after the fix: 157, 115 ms, 25 ms). Connections in "idle in transaction" fell from 52 to 5
and the pool kept its open idle connections, as it should; memory stayed at 291 MB. The recovery step after the
first (pre-fix) ramp read 38 requests per second, but the host's load average was 30 at that moment from the other
workload (read by hand; that run's JSON has no load samples), so that one is not a measurement of the API.

## Rate limits

Server with the limits as shipped (PR #61), `RATE_LIMIT_TRUSTED_PROXIES=1`, the fix in place.

| Run | Load | Sent | Req/s | ok/s | 429 | Errors | p95 ms (ok and 429) | /health p95 ms |
|---|---|---|---|---|---|---|---|---|
| Spread, human pace | 22 users on the 11 accounts (two tabs each), 3 s mean think time, logins on, 60 s | 451 | 7.1 | 7.1 | 0 | 0 | 102 | 6 |
| Over budget | 11 users, one per account, no think time, 30 s | 13,379 | 446 | 145 | 9,026 | 0 | 71 | 33 |
| Over budget | 44 users (four per account), no think time, 30 s | 10,067 | 333 | 77 | 7,743 | 0 | 393 | 746 |

- Legitimate spread traffic is not blocked: per-account keys work as intended (no shared budget across accounts,
  and the per-address login limit counted each user's own address).
- The 429 path is cheap in CPU but not free in the database: in these runs the audit middleware wrote one
  `access_rate_limited` row for every refused patient-data request (12,103 rows in these two runs, counted in the
  database, not in the run JSON). On main a 429 now adds one to `event_count` on one aggregated row per identity,
  method, route template and minute ([audit_store.py](../../backend/app/data/audit_store.py)): bounded rows, but
  still one database write per refused request. At four users per account the refused
  requests took the useful throughput from 145 to 77 per second. That is the HIPAA rule working as designed, not a
  defect; a flood from many accounts or addresses would need a limit at the edge (Railway or a CDN) in front of the
  API.
- `RATELIMIT_ENABLED=false` in the environment (or `.env`) turns every limit off: slowapi reads it on its own. Used
  here on purpose for the raw-capacity runs; production must not have it set. Added to the README's rate-limit
  settings.

## Production (capped, owner approved)

Target `https://predictive-care-api-production-4b9ed00b.up.railway.app`, demo logins only, `--profile prod`: GET only
(patient list and detail, approvals queue, `/schedule/care-team`, `/pharmacy/inventory`, `/patients/me`,
`/notifications/preferences`, `/auth/me`), open loop at 2, 5, 10, 15 and 20 requests per second for 60 s each,
hard cap 20 per second and 300 s in the harness, auto-stop at errors > 5% or p95 > 5 s (checked every 5 s). No
writes, no emails, no retrain, no `/ops`. One login per account (11, at most 9 a minute) and one patient-list
call per caregiver account to find its patients (7).

| Step | Sent | ok | 429 | 5xx / transport | p50 ms | p95 ms | p99 ms | max ms |
|---|---|---|---|---|---|---|---|---|
| 2/s | 120 | 120 | 0 | 0 | 201 | 506 | 534 | 547 |
| 5/s | 300 | 300 | 0 | 0 | 202 | 488 | 541 | 645 |
| 10/s | 600 | 600 | 0 | 0 | 212 | 523 | 717 | 1,104 |
| 15/s | 900 | 900 | 0 | 0 | 209 | 527 | 733 | 870 |
| 20/s | 1,188 | 1,181 | 7 | 0 | 242 | 792 | 1,583 | 2,067 |

Latency includes the network from the test laptop. At 20 per second the slowest route was the admin's patient list
(p95 1.9 s: model risk for 50 rows, one feature query each); patient detail p95 0.67 s, `/patients/me` p95 0.72 s.
The 7 429s were per-account budgets, not overload: at 20 per second over 11 accounts each patient account sent about
62 `/patients/me` a minute against its 60 (5 of the 7), plus one admin list and one inventory call.

Requests: 3,108 in the steps + 11 logins + 7 setup list calls = 3,126. Every one of them except the 261 `GET
/auth/me` writes an audit row, so about 2,865 rows were added to production's `audit_log`.

## Tuning recommendations (not changed in this PR)

- `DB_POOL_SIZE=40`, `DB_MAX_OVERFLOW=20` for the single production process, if the Railway Postgres plan allows 60+
  connections for it (Postgres default `max_connections` is 100; training and `/ops/drift` use the sync engine with the
  same pool settings). Follow-up: the sync engine now has its own `DB_SYNC_POOL_SIZE` / `DB_SYNC_MAX_OVERFLOW`
  (5 / 5), and startup checks the total against `max_connections`; see README "Database connections".
- Keep one uvicorn worker for now. More workers did not help here, and with `RATE_LIMIT_STORAGE_URI=memory://` each
  worker counts on its own, so N workers give every account N times its budget; use a shared store (Redis) first.
- If the admin list or SHAP routes become the limit, run `_attach_list_risk` and `_predict_with_shap` in a thread
  like the login; they were 20 to 30 ms per call here, well behind the two fixed and tuned items above.

## Reproduce

```bash
cd backend
pip install psutil            # local sampling only
# API: uvicorn app.main:app --port 8000 with RATE_LIMIT_TRUSTED_PROXIES=1 (and RATELIMIT_ENABLED=false for raw capacity)
python -m load.loadtest --base http://127.0.0.1:8000 --users 5,10,20,40,80,160 --step-seconds 30 --logins \
    --recover-users 5 --server-pid <uvicorn pid> --pg-pid <postmaster pid> --pg-dsn postgresql://... --out run.json
python -m load.loadtest --base http://127.0.0.1:8000 --users 22 --think 3 --logins --step-seconds 60   # spread, limits on
python -m load.loadtest --base <production URL> --profile prod --rps 2,5,10,15,20 --step-seconds 60 \
    --stop-error-rate 0.05 --stop-p95 5 --out prod.json
```
