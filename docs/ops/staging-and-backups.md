# Staging and backups

How the staging environment is made, how to deploy to it, how to back up production and restore the backup,
and what the first drill measured (2026-11-29, UTC).

| | Production | Staging |
|---|---|---|
| Railway project | `feisty-education` (`279aa03c-6da3-4c41-8886-a446ec5c35e9`) | same project |
| Railway environment | `production` | `staging` |
| API | https://predictive-care-api-production-4b9ed00b.up.railway.app | https://predictive-care-api-staging.up.railway.app |
| Postgres | service `predictive-care`, volume `postgres-volume` | same service name, its own `postgres-volume` instance |
| Models volume | `predictive-care-api-volume` at `/app/data/models` | its own instance, same mount path |
| Frontend | Vercel project `predictive-care`, https://predictive-care.vercel.app | Vercel project `predictive-care-staging`, https://predictive-care-staging.vercel.app |

Commands run from a directory linked with
`railway link --project 279aa03c-6da3-4c41-8886-a446ec5c35e9 --environment staging --service predictive-care-api`.
Rules for every command below: name the environment on each Railway command (`-e staging` or `-e production`)
instead of relying on the linked one, never print variable values (`railway variable list --kv`,
`railway variable list --json` and `railway environment config --json` all print raw values, so pipe them through a
filter that keeps names only), and never write to production during a drill.

## How staging was made

1. Duplicate production, giving staging its own secrets and the console email sender from the first deploy.
   The values are generated in the shell, so they are never typed or printed:

   ```bash
   railway environment new staging --duplicate production \
     --service-config predictive-care-api variables.JWT_SECRET.value "$(openssl rand -hex 32)" \
     --service-config predictive-care-api variables.OPS_TOKEN.value "$(openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | head -c 43)" \
     --service-config predictive-care-api variables.EMAIL_PROVIDER.value console \
     --service-config predictive-care variables.POSTGRES_PASSWORD.value "$(openssl rand -hex 16)"
   ```

   The duplicate has both services, the API's `*.up.railway.app` domain, and new, empty volume instances
   (`railway volume -e staging list` showed 0 MB on both). The private network is per environment, so the API's
   `DATABASE_URL` reference (`${{predictive-care.PGHOST}}` and friends) resolves to the staging Postgres. Checked:
   right after creation the staging database had the 27 tables `init_db()` creates and 0 patients.

2. Remove the production secrets staging does not need (staging only):

   ```bash
   for k in BREVO_API_KEY SMTP_PASSWORD SMTP_USER SMTP_HOST SMTP_PORT GROQ_API_KEY; do
     railway variable delete "$k" -e staging -s predictive-care-api
   done
   ```

   With no email credentials and `EMAIL_PROVIDER=console`, staging cannot send real email: sign-up, reset, invite
   and notification mails are logged instead. Without `GROQ_API_KEY` (and no Bedrock settings) narratives fall back
   to the template result ("all providers failed" in `app/services/narratives.py`). To test live narratives on
   staging, set a separate Groq key there; do not reuse the production key.

3. Point the links and CORS at the staging frontend (non-secret):

   ```bash
   F=https://predictive-care-staging.vercel.app
   railway variable set -e staging -s predictive-care-api --skip-deploys \
     "FRONTEND_URL=$F" "NOTIFY_APP_URL=$F" "ONBOARDING_VERIFY_URL=$F/signup/verify" \
     "PASSWORD_RESET_URL=$F/reset-password/confirm" "STAFF_INVITE_URL=$F/invite/accept"
   ```

   Everything else (pool sizes, `DEMO_LOGINS`, `EMAIL_FROM`, and `RATE_LIMIT_TRUSTED_PROXIES` if production sets it) is
   copied from production.

### Why staging keeps `ENVIRONMENT=production`

`ENVIRONMENT` is read in two places only, and both are security checks
(`app/services/auth.py`, `cors_origins()` in `app/main.py`). With `production` the API refuses to start with the
default `JWT_SECRET` or one shorter than 32 characters, with a localhost `DATABASE_URL`, or with password-equals-username accounts unless
`DEMO_LOGINS=true`; and CORS allows only `FRONTEND_URL`. Any other value lets all three start (the secret and the
demo accounts with a warning, the localhost database without one), turns demo logins on when `DEMO_LOGINS` is unset,
and adds `http://localhost:3000` and `http://127.0.0.1:3000` to the allowed origins. Staging is there to catch what would
break in production, so it runs with the same checks. Railway's own `RAILWAY_ENVIRONMENT_NAME` (`staging`) tells the
two apart in logs and shells.

### Staging frontend

A separate Vercel project, so the production project's settings and domains are never touched:

```bash
rsync -a --exclude node_modules --exclude .next frontend/ /tmp/fe-staging/ && cd /tmp/fe-staging
vercel project add predictive-care-staging
vercel link --yes --project predictive-care-staging
printf '%s' https://predictive-care-api-staging.up.railway.app | vercel env add NEXT_PUBLIC_API_BASE production
# a project made from the CLI has no framework preset, and the first build failed looking for "dist"
vercel api "/v9/projects/<project id>?teamId=<team id>" -X PATCH -F framework=nextjs   # ids from .vercel/project.json
vercel deploy --prod --yes
```

The project variable wins over the committed `frontend/.env.production` (which names the production API), because
Next.js never overrides a variable that is already set in the build environment. Checked: the deployed bundle
contains the staging API address and not the production one.

## Deploying to staging

- Backend: the staging API keeps the GitHub source copied from production (repository
  `SushantTusharJoshi/predictive-care`, root directory `backend`); its first deployment built `main` at
  `a230e92` when the environment was created. Pushes to `main` do not deploy staging: `ac14cd1` and `26b294a`
  landed on `main` afterwards and no staging deployment followed. Deploy by hand from a checkout of the commit,
  at the repo root, as [deploy.yml](../../.github/workflows/deploy.yml) does for production (used for `26b294a`,
  live in about 30 seconds):

  ```bash
  git worktree add --detach ../main-src origin/main && cd ../main-src
  railway up -p 279aa03c-6da3-4c41-8886-a446ec5c35e9 -e staging -s predictive-care-api --detach -m "staging: main $(git log -1 --format=%h)"
  railway redeploy -e staging -s predictive-care-api --yes   # same image, picks up variable changes
  ```

  The `Deploy` workflow cannot deploy staging: its `RAILWAY_TOKEN` is a project token for the production
  environment. Give staging its own workflow and token if it should deploy from CI.
- Frontend: rerun `vercel deploy --prod --yes` in the linked copy. "prod" there is the production target of the
  `predictive-care-staging` project, not the production site.
- Models: a new models volume is empty and `/health` says `"models_loaded": false`. Train in the staging service,
  then redeploy so the API loads the bundle:

  ```bash
  railway ssh -e staging -s predictive-care-api -- bash -c 'cd /app && python -m app.ml.train --model-dir /app/data/models'
  railway redeploy -e staging -s predictive-care-api --yes
  ```

## Backup (production, read-only)

This is the manual method used in the first drill; the scheduled one is in [Nightly backups](#nightly-backups).
Railway's own volume backups were not used: the CLI (v5.76) has no backup command
and the plan's backup feature was not checked. The drill used a logical backup with `pg_dump` (custom format), run
inside the production Postgres container, because that image has the matching client (`pg_dump` 18.7) and the API
image has none. The output is streamed to the operator's machine; nothing is written in the production container.
`pg_dump` reads in a read-only transaction of its own, and the `psql` query runs with
`default_transaction_read_only=on`.

```bash
railway ssh -p 279aa03c-6da3-4c41-8886-a446ec5c35e9 -e production -s predictive-care -- \
  bash -c 'set -o pipefail; echo "start $(date -u +%FT%TZ)" >&2;
    PGOPTIONS="-c default_transaction_read_only=on" psql -h localhost -U "$PGUSER" -d "$PGDATABASE" -X -Atc "select now(), pg_current_wal_lsn()" >&2;
    nice -n 10 pg_dump -h localhost -U "$PGUSER" -d "$PGDATABASE" -Fc -Z 6 | tee >(sha256sum | sed "s/^/remote_sha /" >&2);
    echo "pg_dump_exit ${PIPESTATUS[0]} end $(date -u +%FT%TZ)" >&2; sleep 2' > prod.dump 2> prod.dump.log
shasum -a 256 prod.dump    # must equal remote_sha in prod.dump.log
```

The dump holds the whole synthetic database. Keep it out of the repository and delete it when the drill is over.

## Restore (into staging)

`railway ssh` drops long uploads: a 64 MiB piece failed every time, 16 MiB pieces went through with a few retries.
Split the dump, send each piece with its sha256 checked on arrival, then join and restore inside staging:

```bash
mkdir parts && split -b 16m prod.dump parts/part.
cd parts
for f in part.*; do
  want=$(shasum -a 256 "$f" | cut -d' ' -f1)
  for try in 1 2 3 4 5 6; do
    got=$(railway ssh -p 279aa03c-6da3-4c41-8886-a446ec5c35e9 -e staging -s predictive-care -- \
      bash -c "mkdir -p /tmp/drill && cat > /tmp/drill/$f && sha256sum /tmp/drill/$f | cut -d' ' -f1" < "$f" 2>/dev/null | tail -1)
    [ "$got" = "$want" ] && { echo "$f ok"; break; }
    echo "$f retry $try"; sleep $((try * 2))
  done
done
```

```bash
# in staging only: join, check the whole file, restore in the background (survives a dropped session)
railway ssh -e staging -s predictive-care -- bash -c 'cd /tmp/drill && cat part.* > prod.dump && rm part.* && sha256sum prod.dump'
railway ssh -e staging -s predictive-care -- bash -c 'cd /tmp/drill && nohup bash -c "date -u; \
  pg_restore -h localhost -U \"\$PGUSER\" -d \"\$PGDATABASE\" --clean --if-exists --no-owner --no-privileges -j 4 --exit-on-error prod.dump; \
  echo restore_exit \$?; date -u" > restore.log 2>&1 < /dev/null &'
railway ssh -e staging -s predictive-care -- cat /tmp/drill/restore.log     # wait for restore_exit 0
railway ssh -e staging -s predictive-care -- rm -rf /tmp/drill
```

`--clean --if-exists` drops and recreates every object, including the empty tables the staging API created at
startup. Never run it with `-e production` as a drill. Restoring production itself is an owner decision; the same
steps apply, but check the free space first (see Costs and limits).

### Verify

Run this read-only fingerprint in both environments and diff the output: an exact row count per table, plus
checksums over MRNs, care teams and patient logins.

```sql
SELECT 'count', table_name,
       (xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM %I.%I', table_schema, table_name), false, true, '')))[1]::text
FROM information_schema.tables
WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
ORDER BY table_name;
SELECT 'mrn', count(mrn)::text || ' non-null', md5(string_agg(patient_id::text || ':' || coalesce(mrn, ''), ',' ORDER BY patient_id)) FROM patients;
SELECT 'care_team', count(*)::text || ' rows', md5(string_agg(patient_id::text || ':' || staff_username || ':' || role, ',' ORDER BY patient_id, staff_username)) FROM care_team;
SELECT 'patient_accounts', count(*)::text || ' rows', md5(string_agg(username || ':' || patient_id::text, ',' ORDER BY username)) FROM patient_accounts;
```

```bash
sql=$(base64 < verify.sql | tr -d '\n')
for e in production staging; do
  railway ssh -p 279aa03c-6da3-4c41-8886-a446ec5c35e9 -e "$e" -s predictive-care -- \
    bash -c "echo $sql | base64 -d | PGOPTIONS='-c default_transaction_read_only=on' psql -h localhost -U \"\$PGUSER\" -d \"\$PGDATABASE\" -X -At -F '|'" > "$e.txt"
done
diff production.txt staging.txt
```

Take the production fingerprint just before and just after the dump; if the two differ, the app wrote during the
dump and only the unchanged tables can be compared exactly.

## Drill results (2026-11-29)

| Step | Measured |
|---|---|
| Backup | `pg_dump -Fc -Z 6`: 418,933,134 bytes (400 MiB) from a 2,574 MB database, 62 s in `pg_dump` (02:34:10 to 02:35:12 UTC), 66 s including the stream; sha256 matched on both ends |
| Transfer to staging | 25 pieces of 16 MiB, about 3.5 minutes over two runs: one piece failed three tries in a row and ended the first run, the second run skipped the pieces already there and needed retries on several more; every piece and the joined file matched their sha256 |
| Restore | `pg_restore -j 4`: 189 s (02:45:00 to 02:48:09 UTC), exit 0; 2,251 MB in staging afterwards (production carries more bloat) |
| Models | `python -m app.ml.train`: 18 s on 9,591 patients, bundle `20261129T024855Z-a230e92` |
| API back with models | `railway redeploy`: `/health` returned `"models_loaded": true` 42 s later |

Verified:

- Production fingerprint before and after the dump was identical, so the dump is a clean point in time.
- Staging after the restore matched production exactly: all 27 tables (for example `patients` 10,000,
  `adherence_events` 11,225,020, `pharmacy_refills` 315,749, `vitals` 152,995, `care_team` 40,000,
  `audit_log` 3,112), 10,000 non-null MRNs with the same checksum, and the same care-team and patient-login checksums.
- At startup the staging API logged "MRNs assigned to 0 patients" (none missing), loaded the three models and
  passed the production startup checks.
- CORS on the staging API: a preflight from `https://predictive-care-staging.vercel.app` got
  `access-control-allow-origin`; the production frontend origin and `http://localhost:3000` got 400.
- An unauthenticated `GET /patients` on staging returned 401 and was audited.
- Production `/health` was unchanged throughout (`models_loaded: true`, version `20261128T015035Z-nogit`), and its
  variables still include the email and LLM keys that were removed from staging.

RTO (time to recover): about 9 minutes of measured steps from a fresh dump to a healthy API with models
(66 s backup + about 3.5 min transfer + 189 s restore + 18 s training + 42 s redeploy). The drill took 16 minutes of
wall clock (dump start 02:34:10, staging healthy with models 02:50:14), including a failed first transfer with
64 MiB pieces and the staging frontend deploy done in between. If the models volume survives, training is not needed.

RPO (data you can lose): this backup is the database as of 02:34:10 UTC (WAL position `2/8A4759D8`). At the time
there was no scheduled backup. Since the nightly backup below, the RPO is at most about 24 hours.

## Nightly backups

A Railway cron service in production runs [backup.sh](../../infra/railway/backup/backup.sh) every night and keeps
the dumps on its own volume. It only reads production: `pg_dump` uses its own read-only transaction and every session
starts with `default_transaction_read_only=on`.

| | |
|---|---|
| Service | `backup-cron` (production only; staging has no instance), image built from [infra/railway/backup](../../infra/railway/backup/Dockerfile) (`postgres:18`, `pg_dump` 18.7, plus `curl` and `jq` for the alert email) |
| Schedule | `33 5 * * *` (05:33 UTC daily; Railway cron is UTC and may start a minute or so late), restart policy `NEVER` |
| Variables | `DATABASE_URL=${{predictive-care.DATABASE_URL}}` (a reference to the private-network URL; the value is never copied), `BACKUP_DIR=/backups`, `KEEP=7`, and for [Failure alerts](#failure-alerts) `BREVO_API_KEY` and `EMAIL_FROM` |
| Volume | `backup-cron-volume` at `/backups`, 5,000 MB |
| Files | `predictive-care-<UTC stamp>.dump` (`pg_dump -Fc -Z 6`), `.dump.sha256` (for `sha256sum -c`), `.dump.counts` (exact row count per table, taken just before and just after the dump) |
| Retention | the newest 7 dumps; older ones are removed only after a new dump succeeded, so a run needs room for 8 |

Each run logs one line with the file, size, `pg_dump` seconds, table count and whether the row counts were the same
before and after the dump (if not, it names the tables that changed), then the sha256, what was removed, and the
space left. No connection string is printed. A failed run exits non-zero and leaves no file behind (tested locally
with a failing `pg_dump`; no failed run has been seen on Railway yet). A failed run, or a good run that leaves under
15 % of the volume free, sends one email; see [Failure alerts](#failure-alerts).

05:33 keeps clear of the `ops-notify` run at :37 (see [Scheduler](#scheduler)); each `/ops` call writes an
`audit_log` row, which would show up as a count change during the dump.

### How it was set up

The Railway environment ID and service IDs below are not secrets. From the linked directory (production):

```bash
railway add -s backup-cron -v 'DATABASE_URL=${{predictive-care.DATABASE_URL}}' -v BACKUP_DIR=/backups -v KEEP=7
railway volume -s 537c6d13-e6b7-4063-9e93-bc06b90cfb27 -e production add --mount-path /backups   # by name the CLI panicked
```

Settings: `railway environment edit ... deploy.cronSchedule` answered "No changes to apply" and the
`serviceInstanceUpdate` mutation rejected `cronSchedule` ("Problem processing request"; it did accept
`restartPolicyType: NEVER`). An environment patch through the API worked:

```bash
railway api 'mutation($e:String!,$p:EnvironmentConfig){environmentPatchCommit(environmentId:$e, patch:$p,
  commitMessage:"backup-cron schedule", skipDeploys:true)}' \
  --raw-var e=0547d46e-7d8f-4ce2-8b49-7bba3c9a3749 \
  --var 'p={"services":{"537c6d13-e6b7-4063-9e93-bc06b90cfb27":{"deploy":{"cronSchedule":"33 5 * * *"},
         "build":{"builder":"DOCKERFILE","dockerfilePath":"Dockerfile"}}}}'
railway api 'query{serviceInstance(serviceId:"537c6d13-e6b7-4063-9e93-bc06b90cfb27",
  environmentId:"0547d46e-7d8f-4ce2-8b49-7bba3c9a3749"){cronSchedule nextCronRunAt restartPolicyType startCommand}}'
```

Deploy (and redeploy after changing `backup.sh`) from the repo:

```bash
cd infra/railway
railway up backup --path-as-root -p 279aa03c-6da3-4c41-8886-a446ec5c35e9 -e production -s backup-cron --detach
```

A `railway.json` in the upload was ignored (the deployment's file manifest was empty), so the settings live on the
service, not in the repo. Pin the builder as above: `railway service redeploy` rebuilt with Railpack and failed
before it was pinned. With a schedule set, a deploy does not start a run; the first deploy, made before the schedule
existed, ran the backup straight away.

Run it now, list runs, read the log:

```bash
railway cron run -s backup-cron -e production --yes
railway cron list -s backup-cron -e production
railway logs -s backup-cron -e production
```

First runs (2026-11-29):

| Run | Result |
|---|---|
| 12:21:55 UTC (first deploy) | 418,933,157 bytes, `pg_dump` 39 s, 27 tables, counts the same before and after, sha256 `382ea7c8...` |
| 12:28:38 UTC (`railway cron run`) | 418,933,254 bytes, `pg_dump` 42 s, 27 tables, counts the same; 2 dumps kept, 3,799 MB free |
| 12:46:54 UTC (`railway cron run`, final script) | 418,933,310 bytes, `pg_dump` 41 s, 27 tables, counts the same; run 45 s, 3 dumps kept, 3,399 MB free |

Later target: copy each dump and its sidecars to S3 once AWS is approved (a bucket with versioning, server-side
encryption and a lifecycle rule, written by a role that can only put objects under one prefix). The volume copy stays
as the fast path; S3 adds a copy outside Railway. Not checked: Railway buckets (`railway bucket`) and the Postgres
point-in-time recovery feature (`railway postgres`), both listed by CLI v5.76.

## Restore from a nightly file

A cron container exits when the run is done, and `railway ssh` and `railway volume files` need a running one. So
hold one open, copy the file out, release the hold, then restore into staging as in
[Restore (into staging)](#restore-into-staging). Measured on 2026-11-29 with the 12:21:55 dump.

1. Hold a container open. A run uses the latest deployment's settings, so deploy after the patch:

   ```bash
   railway api 'mutation($e:String!,$p:EnvironmentConfig){environmentPatchCommit(environmentId:$e, patch:$p,
     commitMessage:"backup-cron: hold for a restore", skipDeploys:true)}' \
     --raw-var e=0547d46e-7d8f-4ce2-8b49-7bba3c9a3749 \
     --var 'p={"services":{"537c6d13-e6b7-4063-9e93-bc06b90cfb27":{"deploy":{"startCommand":"sleep 3600"}}}}'
   (cd infra/railway && railway up backup --path-as-root -p 279aa03c-6da3-4c41-8886-a446ec5c35e9 -e production -s backup-cron --detach)
   railway cron run -s backup-cron -e production --yes     # wait until `railway cron list` shows RUNNING
   ```

2. Copy the file and its sidecars out and check them (400 MiB in 93 s; `railway volume files download` also works but
   ran at about 0.3 MB/s):

   ```bash
   F=predictive-care-20261129T122155Z.dump     # pick one: railway volume -e production files --volume backup-cron-volume list /
   for x in "$F" "$F.sha256" "$F.counts"; do
     railway ssh -p 279aa03c-6da3-4c41-8886-a446ec5c35e9 -e production -s backup-cron -- cat "/backups/$x" > "$x"
   done
   shasum -a 256 -c "$F.sha256"
   ```

3. Release the hold right away (same patch with `"startCommand":null`, then the same `railway up`), and check that
   `serviceInstance` shows `startCommand: null`. Left in place, the nightly runs would only sleep; a held container
   also makes Railway skip a scheduled run that falls due while it is up.

4. Send the file to staging in 16 MiB pieces, join it, check the sha256 and run `pg_restore` there, exactly as in
   [Restore (into staging)](#restore-into-staging) (name the joined file after `$F`). Measured: 25 pieces in 253 s with
   19 retries, every piece and the joined file matched; `pg_restore -j 4` 163 s (12:41:26 to 12:44:09 UTC), exit 0.

5. Compare the staging counts with the dump's own counts. The `after|` lines of `.counts` are the source counts; run
   the count query from [Verify](#verify) (first statement only) in staging and diff:

   ```bash
   grep '^after|' "$F.counts" | cut -d'|' -f2- > dump.txt
   diff dump.txt staging.txt && echo match
   ```

   Result: all 27 tables matched (for example `patients` 10,000, `adherence_events` 11,225,020,
   `pharmacy_refills` 315,749, `vitals` 152,995, `care_team` 40,000, `audit_log` 3,113). Staging `/health` stayed
   healthy with models loaded. The copies in staging `/tmp` and on the operator's machine were deleted afterwards.

## Scheduler

GitHub's scheduled workflows are best effort: on the night before 2026-11-29 only Notify ran here, and the Monitor
run at 06:17 UTC was skipped. Three Railway cron services now call the `/ops` endpoints directly with
[ops.py](../../infra/railway/ops-cron/ops.py) (standard library only); the job comes from each service's `OPS_JOB`.
The GitHub workflows stay as a backup.

| Service | `OPS_JOB` | Railway schedule (UTC) | Calls | GitHub backup |
|---|---|---|---|---|
| `ops-notify` | `notify` | `7,22,37,52 * * * *` | `POST /ops/notify`, then `POST /ops/alerts/evaluate` (care-team alerts; each runs even if the other fails; a 503 `Models not loaded` or a 429 is logged as a skip) | `notify.yml`, every 15 minutes |
| `ops-monitor` | `monitor` | `5 6 * * *` | `GET /ops/drift`; on `drift`, `POST /ops/retrain?trigger=drift` and wait | `monitor.yml`, 06:17 |
| `ops-retrain` | `retrain` | `29 7 * * 1` (Mondays) | `POST /ops/retrain?trigger=schedule`, then poll `GET /ops/retrain` up to 90 minutes | `retrain.yml`, Mondays 07:41 |

All three: variables `OPS_TOKEN=${{predictive-care-api.OPS_TOKEN}}`,
`API_BASE=https://${{predictive-care-api.RAILWAY_PUBLIC_DOMAIN}}`, `OPS_JOB`, and `BREVO_API_KEY` and `EMAIL_FROM` for
[Failure alerts](#failure-alerts); restart policy `NEVER`; Dockerfile
builder; no volume; production only. Created and deployed like `backup-cron` (`railway add`, the same patch with
`cronSchedule` and `variables.OPS_JOB.value`, then `railway up ops-cron --path-as-root ... -s <service>`).
Service IDs: `ops-notify` `42e12fa6-72cf-44f4-9273-3570ed3544b1`, `ops-monitor` `8c61ee39-c021-46a5-84ac-57fe8f6291ff`,
`ops-retrain` `6f9263ea-041f-4a68-9cb6-ee28104ffc7d`.

Running both schedulers is safe. Notify sends each reminder once (one run at a time per worker, a UNIQUE claim
across workers), and the Railway minutes sit between GitHub's. A second retrain gets 409 and follows the running one.
The drift check only reads (plus one audit row). The Railway monitor runs before GitHub's, logs the result and starts
the retrain on drift; opening the `drift` and `storage` issues stays with `monitor.yml`. A failed call, a failed or
unverified retrain exits non-zero (checked against a local stub) and sends one email ([Failure alerts](#failure-alerts)). The token is never printed.

Checked on 2026-11-29: a manual `ops-notify` run and the first scheduled one (due 12:37, started 12:38:07 UTC) both
ended `EXITED` and logged `notify sent=0 already_sent=0 ... failed=0 cap=250 cap_reached=False`. A manual `ops-monitor` run logged
`drift status=ok model=20261128T015035Z-nogit n_live=10000 drifting=- storage=unknown (storage query failed (TypeError))`;
the storage section of `/ops/drift` fails in production today, which this change does not touch. `ops-retrain` was not
run by hand (it would retrain production); its code was checked against a local stub of the API.

### Staging and the clinic simulator

| Service | Environment | Schedule (UTC) | What it runs |
|---|---|---|---|
| `ops-notify-staging` | staging | `7,22,37,52 * * * *` | `ops.py` with `OPS_JOB=notify` against the staging API (staging's API is set to `EMAIL_PROVIDER=console`, so reminders are logged, not sent; the service has no Brevo key, so a failure is logged without an email; as set on 2026-12-03) |
| `clinic-sim` | staging (production after the staging check) | `40 5 * * *` | `python -m app.sim.clinic daily` from `backend/` (the API's Dockerfile, GitHub `main`): writes yesterday's simulated day before the 06:05 drift check; a day already in the ledger is skipped |

`clinic-sim` variables: `DATABASE_URL=${{predictive-care-api.DATABASE_URL}}`,
`DATABASE_URL_SYNC=${{predictive-care.DATABASE_URL}}`, `ENVIRONMENT=production`, `CLINIC_SIM_ENABLED=true` (on this
service only; the API never sets it). See [the simulator](clinic-sim.md#railway-cron-service).
Checked on 2026-12-03: a manual staging run exited in 2 s with `days_written 0`, `already_simulated_through 2026-12-02`.

### The other repositories (proposed, not set up)

These nightly jobs are GitHub workflows and were also skipped that night: `pg-mcp-server` `security-drift.yml`
(06:07), `llm-eval-kit` `guardrails.yml` (06:17) and `live.yml` (06:30), `ai-playlist-mixer` `drift.yml` (07:13). Each
has `workflow_dispatch`, and none changes behaviour by trigger (`live.yml` only prints the event name;
`security-drift.yml` has a `dry_run` input that defaults to false).

Simplest reliable trigger: one more cron service in this project, for example `gh-dispatch` at `45 7 * * *`, that for
each workflow asks whether a scheduled run started today and dispatches one only if not, so GitHub's own schedule
stays first and nothing runs twice:

```bash
# per repo/workflow, with GH_TOKEN from a Railway variable
today=$(date -u +%F)
n=$(curl -sS -H "Authorization: Bearer $GH_TOKEN" -H "Accept: application/vnd.github+json" \
  "https://api.github.com/repos/SushantTusharJoshi/$repo/actions/workflows/$wf/runs?event=schedule&created=%3E%3D$today&per_page=1" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["total_count"])')
[ "$n" = 0 ] && curl -sS --fail-with-body -X POST -H "Authorization: Bearer $GH_TOKEN" \
  -H "Accept: application/vnd.github+json" \
  "https://api.github.com/repos/SushantTusharJoshi/$repo/actions/workflows/$wf/dispatches" -d '{"ref":"main"}'
```

What the owner must do first (no token has been created):

1. GitHub, Settings, Developer settings, Personal access tokens, Fine-grained tokens, Generate new token. Name
   `railway-gh-dispatch`; resource owner `SushantTusharJoshi`; expiration up to one year (note the date);
   Repository access "Only select repositories": `pg-mcp-server`, `llm-eval-kit`, `ai-playlist-mixer`; Repository
   permissions: Actions "Read and write" (Metadata "Read-only" is added by GitHub). Nothing else.
2. Store it on Railway without it touching the shell history or the screen:
   `railway add -s gh-dispatch` from the linked directory, then
   `pbpaste | railway variable set -e production -s gh-dispatch --stdin GH_TOKEN --skip-deploys` with the token on the
   clipboard, and clear the clipboard.
3. Say so; the script and its schedule then follow in a separate change, tested with one dispatch per repository.

## Failure alerts

All four cron services email the owner when a run fails, so a failure is no longer silent. The email goes straight
to the Brevo HTTPS API (`POST https://api.brevo.com/v3/smtp/email`), not through the PredictiveCare API, because the
API being down is one of the failures to report; Railway blocks SMTP and allows HTTPS.

| | |
|---|---|
| When | `ops-notify`, `ops-monitor`, `ops-retrain`: any run that exits non-zero (a failed or refused call, a failed or unverified retrain, a missing `API_BASE` or `OPS_TOKEN`, an unexpected exception). `backup-cron`: any run that exits non-zero, and a run whose dump succeeded but left under 15 % of the backup volume free (`MIN_FREE_PCT`, default 15). |
| Not | a successful run (no daily mail). One email per failed run: if the API is down for an hour, `ops-notify` sends one for each of its 4 runs in that hour. |
| To | `ALERT_EMAIL` if set on the service, else `EMAIL_FROM` (the API's sender address). No `ALERT_EMAIL` is set today. |
| From | `EMAIL_FROM`, shown as "PredictiveCare ops" |
| Variables | on each of the four services, as references to the API service only, never copied values: `BREVO_API_KEY=${{predictive-care-api.BREVO_API_KEY}}`, `EMAIL_FROM=${{predictive-care-api.EMAIL_FROM}}` |
| Says | subject `[PredictiveCare] <service> failed` (backup: `backup-cron: backup failed` or `backup-cron: backup volume low on space`); the service, project and environment, the time in UTC, the error (ops: the exit message, for example `GET /ops/drift failed: URLError`, or the exception class only; backup: the exit code and the `backup.sh` line), and the last 8 lines the script printed itself (ops: statuses and counts; backup: counts, sizes, file names). `pg_dump` and `psql` error output is not quoted; it stays in `railway logs`. |
| Send fails | the log says `alert send failed: HTTP <code>` (or `alert not sent: BREVO_API_KEY or EMAIL_FROM is not set`) and the run still exits non-zero, so Railway shows it failed. A low-space alert that cannot be sent fails the backup run for the same reason. |

Neither script prints the key, the addresses or the database URL; a sent alert logs only `alert sent status=<code>`.
Code: `send_alert` in [ops.py](../../infra/railway/ops-cron/ops.py), `alert` in
[backup.sh](../../infra/railway/backup/backup.sh). Unit tests (HTTP mocked):
[test_ops_cron_alert.py](../../backend/tests/test_ops_cron_alert.py), run by the CI `test` job. `backup.sh` was
checked with `shellcheck` (no warnings) and run locally with stub `pg_dump`, `psql` and a stub Brevo server: a
failing dump, low space with `MIN_FREE_PCT=101`, Brevo answering 401, and no key.

Set a separate recipient (a run uses the variables of its deployment, so deploy after setting):

```bash
for s in backup-cron ops-notify ops-monitor ops-retrain; do
  railway variable set -e production -s "$s" --skip-deploys "ALERT_EMAIL=<owner address>"
done
cd infra/railway
railway up backup --path-as-root -p 279aa03c-6da3-4c41-8886-a446ec5c35e9 -e production -s backup-cron --detach
for s in ops-notify ops-monitor ops-retrain; do
  railway up ops-cron --path-as-root -p 279aa03c-6da3-4c41-8886-a446ec5c35e9 -e production -s "$s" --detach
done
```

With a schedule set, a deploy does not start a run. `railway redeploy` also picks up variables, but it refuses when
the latest deployment shows `CRASHED` (a failed cron run marks it so); `railway up` always works.

### How to test

One deliberate `ops-monitor` failure sends one real email and touches nothing in production (the API is never
reached). Never test with `ops-retrain` (it retrains production) or by breaking `backup-cron`.

```bash
railway variable set -e production -s ops-monitor --skip-deploys 'API_BASE=https://ops-alert-test.invalid'
railway redeploy -e production -s ops-monitor --yes          # wait for SUCCESS in `railway deployment list`
railway cron run -s ops-monitor -e production --yes
railway logs -e production -s ops-monitor                    # expect `alert sent status=201`
# restore (the reference, in single quotes) and deploy again; the crashed deployment cannot be redeployed
railway variable set -e production -s ops-monitor --skip-deploys 'API_BASE=https://${{predictive-care-api.RAILWAY_PUBLIC_DOMAIN}}'
(cd infra/railway && railway up ops-cron --path-as-root -p 279aa03c-6da3-4c41-8886-a446ec5c35e9 -e production -s ops-monitor --detach)
```

Run on 2026-11-29: the run at 13:12:45 UTC logged two retries, `GET /ops/drift failed: URLError` and
`alert sent status=201` (Brevo accepted the one email; arrival in the inbox was not checked from here), and ended
`CRASHED` after 17 s. `API_BASE` was
restored to the reference above and `ops-monitor` deployed again; `ops-notify`, `ops-retrain` and `backup-cron` were
deployed with the same code. A manual `backup-cron` run at 13:16:03 UTC with the new image ended `EXITED`
(418,936,122 bytes, `pg_dump` 43 s, counts the same, 4 dumps kept, 3,000 MB free) and sent no email.

## Costs and limits to watch

- Staging runs a second API container and a second Postgres around the clock, each billed for memory and CPU
  while up, plus two volumes (Postgres at 3.3 GB used of 4.6 GB on disk after the restore, the models volume small).
- Production's Postgres volume is at 4,164 MB of 5,000 MB (83 %) with a 2.6 GB database. A restore with `--clean`
  needs room for the new copy and its WAL; grow the volume before restoring production, and watch the volume alerts
  at 80, 95 and 100 %.
- Egress: each drill moves the dump out of Railway and back in (about 400 MiB each way).
- Cron services (`backup-cron`, `ops-notify`, `ops-monitor`, `ops-retrain`) are billed only while a run is up:
  about 45 s a night for the backup, a few seconds per ops call. `backup-cron-volume` (5,000 MB) keeps 7 dumps of
  about 400 MiB each (roughly 2.8 GB) and needs room for an eighth during a run; if the database grows, grow the
  volume before that stops fitting (the log's `free_mb` shows the room left).
- Vercel: the staging project is a second project in the same team; its deploys count toward the team's build usage.
- Demo logins are on in staging too (copied `DEMO_LOGINS=true`), so it is public like the demo; the data is synthetic.

## Deleting staging

```bash
railway environment delete staging --yes          # removes the staging service instances and their volume instances
vercel project remove predictive-care-staging
```

Check the name twice: `railway environment delete` takes the environment name, and `production` must never be
passed. Nothing in production depends on staging.
