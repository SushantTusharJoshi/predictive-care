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
default `JWT_SECRET`, with a localhost `DATABASE_URL`, or with password-equals-username accounts unless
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

There is no scheduled backup yet. Railway's own volume backups were not used: the CLI (v5.76) has no backup command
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

RPO (data you can lose): this backup is the database as of 02:34:10 UTC (WAL position `2/8A4759D8`). With no
scheduled backup, production's RPO today is the age of the last manual dump. A daily dump would bound it to 24 hours.

## Costs and limits to watch

- Staging runs a second API container and a second Postgres around the clock, each billed for memory and CPU
  while up, plus two volumes (Postgres at 3.3 GB used of 4.6 GB on disk after the restore, the models volume small).
- Production's Postgres volume is at 4,164 MB of 5,000 MB (83 %) with a 2.6 GB database. A restore with `--clean`
  needs room for the new copy and its WAL; grow the volume before restoring production, and watch the volume alerts
  at 80, 95 and 100 %.
- Egress: each drill moves the dump out of Railway and back in (about 400 MiB each way).
- Vercel: the staging project is a second project in the same team; its deploys count toward the team's build usage.
- Demo logins are on in staging too (copied `DEMO_LOGINS=true`), so it is public like the demo; the data is synthetic.

## Deleting staging

```bash
railway environment delete staging --yes          # removes the staging service instances and their volume instances
vercel project remove predictive-care-staging
```

Check the name twice: `railway environment delete` takes the environment name, and `production` must never be
passed. Nothing in production depends on staging.
