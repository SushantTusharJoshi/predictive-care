#!/usr/bin/env bash
# Nightly logical backup of the production database, run by the Railway cron service `backup-cron`.
#
#   needs: DATABASE_URL (a reference to the Postgres service's private URL), a volume at BACKUP_DIR
#   writes: BACKUP_DIR/predictive-care-<UTC stamp>.dump (pg_dump -Fc) and two sidecars:
#           .sha256 (checkable with `sha256sum -c`) and .counts (exact row count per table, taken just before
#           and just after the dump). Keeps the newest KEEP dumps; older ones are removed
#           only after a new dump has succeeded.
# Read-only against the database: pg_dump reads in its own read-only transaction, and every session here
# starts with default_transaction_read_only=on. Never prints the connection string.
set -euo pipefail

dir=${BACKUP_DIR:-/backups}
keep=${KEEP:-7}
export PGOPTIONS="-c default_transaction_read_only=on"

stamp=$(date -u +%Y%m%dT%H%M%SZ)
name="predictive-care-$stamp.dump"
partial="$dir/.partial-$name"
mkdir -p "$dir"
rm -f "$dir"/.partial-*   # leftovers from a run that was killed
trap 'rm -f "$partial"' EXIT   # a failed run leaves no file behind

counts() {
  psql "$DATABASE_URL" -X -At -F '|' -v ON_ERROR_STOP=1 -c "
    SELECT table_name,
           (xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM %I.%I', table_schema, table_name),
                                                false, true, '')))[1]::text
    FROM information_schema.tables
    WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
    ORDER BY table_name"
}

echo "backup start $(date -u +%FT%TZ) pg_dump $(pg_dump --version | awk '{print $3}') free_mb $(df -Pm "$dir" | awk 'NR==2 {print $4}')"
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
echo "backup ok file $name bytes $(stat -c %s "$dir/$name") dump_seconds $((t1 - t0)) tables $(wc -l <<< "$after") counts_stable $stable"
echo "sha256 $(cut -d' ' -f1 "$dir/$name.sha256")"

# retention: keep the newest $keep dumps with their sidecars
ls -1 "$dir"/predictive-care-*.dump | sort -r | tail -n +"$((keep + 1))" | while read -r old; do
  rm -f "$old" "$old.sha256" "$old.counts"
  echo "removed $(basename "$old")"
done
echo "kept $(ls -1 "$dir"/predictive-care-*.dump | wc -l) dumps, $(du -sm "$dir" | cut -f1) MB, free_mb $(df -Pm "$dir" | awk 'NR==2 {print $4}')"
