#!/usr/bin/env bash
# Nightly logical backup of the production database, run by the Railway cron service `backup-cron`.
#
#   needs: DATABASE_URL (a reference to the Postgres service's private URL), a volume at BACKUP_DIR
#   writes: BACKUP_DIR/predictive-care-<UTC stamp>.dump (pg_dump -Fc) and two sidecars:
#           .sha256 (checkable with `sha256sum -c`) and .counts (exact row count per table, taken just before
#           and just after the dump). Keeps the newest KEEP dumps; older ones are removed
#           only after a new dump has succeeded.
#   alerts: BREVO_API_KEY, EMAIL_FROM (references to the API's), optional ALERT_EMAIL (default EMAIL_FROM). One
#           email through the Brevo HTTPS API when the run fails, or when it succeeds with less than
#           MIN_FREE_PCT (15) percent of the volume free; none otherwise. The email quotes only this script's own
#           lines (counts, sizes, file names), not pg_dump's or psql's error output.
# Read-only against the database: pg_dump reads in its own read-only transaction, and every session here
# starts with default_transaction_read_only=on. Never prints the connection string, the key or the addresses.
set -euo pipefail

dir=${BACKUP_DIR:-/backups}
keep=${KEEP:-7}
min_free_pct=${MIN_FREE_PCT:-15}
service=${RAILWAY_SERVICE_NAME:-backup-cron}
own_log=$(mktemp)   # this script's own lines, quoted by the alert email
line=0
alerted=no   # at most one alert email per run

say() { echo "$*"; echo "$*" >> "$own_log"; }

# alert <subject> <what happened>: one email through Brevo; non-zero when it was not accepted
alert() {
  local from=${EMAIL_FROM:-} to=${ALERT_EMAIL:-${EMAIL_FROM:-}} text status
  alerted=yes
  if [ -z "${BREVO_API_KEY:-}" ] || [ -z "$from" ]; then
    echo "alert not sent: BREVO_API_KEY or EMAIL_FROM is not set"
    return 1
  fi
  text="Job: $service (Railway ${RAILWAY_PROJECT_NAME:-} ${RAILWAY_ENVIRONMENT_NAME:-})
When: $(date -u '+%F %T') UTC
$2

Last log lines:
$(tail -n 8 "$own_log")

Full log: railway logs -s $service -e ${RAILWAY_ENVIRONMENT_NAME:-production}"
  status=$(jq -n --arg from "$from" --arg to "$to" --arg subject "[PredictiveCare] $service: $1" --arg text "$text" \
      '{sender: {name: "PredictiveCare ops", email: $from}, to: [{email: $to}], subject: $subject, textContent: $text}' |
    curl -sS -o /dev/null -w '%{http_code}' --max-time 30 -X POST https://api.brevo.com/v3/smtp/email \
      -H @<(printf 'api-key: %s\n' "$BREVO_API_KEY") -H 'content-type: application/json' -H 'accept: application/json' \
      --data-binary @-) || status=000
  case $status in
    2??) echo "alert sent status=$status" ;;
    *) echo "alert send failed: HTTP $status"; return 1 ;;
  esac
}
export PGOPTIONS="-c default_transaction_read_only=on"

stamp=$(date -u +%Y%m%dT%H%M%SZ)
name="predictive-care-$stamp.dump"
partial="$dir/.partial-$name"
mkdir -p "$dir"
rm -f "$dir"/.partial-*   # leftovers from a run that was killed
on_exit() {
  local rc=$?
  rm -f "$partial"   # a failed run leaves no file behind
  if [ "$rc" -ne 0 ] && [ "$alerted" = no ]; then
    alert "backup failed" "Result: failed with exit code $rc at backup.sh line $line (pg_dump and psql errors are in the full log)" || true
  fi
  rm -f "$own_log"
  exit "$rc"
}
trap 'line=$LINENO' ERR
trap on_exit EXIT

counts() {
  psql "$DATABASE_URL" -X -At -F '|' -v ON_ERROR_STOP=1 -c "
    SELECT table_name,
           (xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM %I.%I', table_schema, table_name),
                                                false, true, '')))[1]::text
    FROM information_schema.tables
    WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
    ORDER BY table_name"
}

say "backup start $(date -u +%FT%TZ) pg_dump $(pg_dump --version | awk '{print $3}') free_mb $(df -Pm "$dir" | awk 'NR==2 {print $4}')"
before=$(counts)
t0=$(date +%s)
pg_dump --dbname="$DATABASE_URL" -Fc -Z 6 -f "$partial"
t1=$(date +%s)
after=$(counts)

mv "$partial" "$dir/$name"
(cd "$dir" && sha256sum "$name" > "$name.sha256")
{ sed 's/^/before|/' <<< "$before"; sed 's/^/after|/' <<< "$after"; } > "$dir/$name.counts"

if [ "$before" = "$after" ]; then
  stable=yes
else
  changed=$( (diff <(echo "$before") <(echo "$after") || true) | awk -F'|' '/^>/ {sub(/^> /, ""); printf "%s ", $1}')
  stable="no, changed during the dump: $changed"
fi
say "backup ok file $name bytes $(stat -c %s "$dir/$name") dump_seconds $((t1 - t0)) tables $(wc -l <<< "$after") counts_stable $stable"
say "sha256 $(cut -d' ' -f1 "$dir/$name.sha256")"

# retention: keep the newest $keep dumps with their sidecars
ls -1 "$dir"/predictive-care-*.dump | sort -r | tail -n +"$((keep + 1))" | while read -r old; do
  rm -f "$old" "$old.sha256" "$old.counts"
  say "removed $(basename "$old")"
done
say "kept $(ls -1 "$dir"/predictive-care-*.dump | wc -l) dumps, $(du -sm "$dir" | cut -f1) MB, free_mb $(df -Pm "$dir" | awk 'NR==2 {print $4}')"

free_pct=$(df -Pk "$dir" | awk 'NR==2 {printf "%d", $4 * 100 / $2}')
if [ "$free_pct" -lt "$min_free_pct" ]; then
  say "low space: ${free_pct}% free on the backup volume, under ${min_free_pct}%"
  alert "backup volume low on space" "Result: the dump succeeded, but only ${free_pct}% of the backup volume is free (alert under ${min_free_pct}%). Grow the volume or lower KEEP before the next dump stops fitting." ||
    exit 1   # the warning must not pass unseen: a failed send fails the run
fi
