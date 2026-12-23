#!/bin/sh
# Dumps PostgreSQL's databases production and staging to the backup volume (issue #30). The
# systemd timer pg-backup.timer runs it every hour as the user pgbackup. README.md says how to
# install it, check it and restore a dump.
#
# It reaches the primary through the NodePort 30432 on whichever of the three machines answers
# first (cluster/postgres/backup.yaml), as the read-only role backup. A dump is written under a
# temporary name, read back with pg_restore --list, and only then given its real name, so every
# dump under a real name is complete. The hourly dumps stay two days. The first dump of each day
# (UTC) also stays a week, as a hard link in daily/ that costs no space.
set -eu

dir=/srv/backups/postgres
export PGHOST=192.168.42.218,192.168.42.29,192.168.42.95 PGPORT=30432 PGUSER=backup
# The role logs in with its password over TLS, never with a client certificate. Without
# sslcertmode=disable, libpq looks for one in the home folder, which systemd keeps out of reach.
export PGSSLMODE=require PGSSLCERTMODE=disable PGCONNECT_TIMEOUT=10
PGPASSWORD=$(cat "${CREDENTIALS_DIRECTORY:?run it through systemd: systemctl start pg-backup}/pg-password")
export PGPASSWORD

stamp=$(date -u +%Y%m%dT%H%MZ)
day=${stamp%%T*}
mkdir -p "$dir/hourly" "$dir/daily"
tmp=
trap 'rm -f "$tmp"' EXIT
for db in production staging; do
  file=$dir/hourly/$db-$stamp.dump
  tmp=$dir/hourly/.$db-$stamp.partial
  pg_dump --format=custom --dbname="$db" --file="$tmp"
  pg_restore --list "$tmp" > /dev/null
  mv "$tmp" "$file"
  if ! ls "$dir/daily/$db-$day"T*.dump > /dev/null 2>&1; then
    ln "$file" "$dir/daily/"
  fi
  echo "$db: $(du -h "$file" | cut -f1) in $file"
done
find "$dir/hourly" -name '*.dump' -mmin +2880 -delete
find "$dir/daily" -name '*.dump' -mtime +7 -delete
date -u +%s > "$dir/last-success"
# The same for the monitoring (bastion/monitoring/alerts.yml, BackupLate), written whole and then
# moved into place, so node_exporter, which reads only *.prom, never sees half a file.
metrics=/var/lib/node_exporter/textfile
if [ -w "$metrics" ]; then
  {
    echo "# HELP pg_backup_last_success_timestamp_seconds When the last hourly dump of both databases finished."
    echo "# TYPE pg_backup_last_success_timestamp_seconds gauge"
    echo "pg_backup_last_success_timestamp_seconds $(date -u +%s)"
    echo "# HELP pg_backup_size_bytes Size of the last dump of each database."
    echo "# TYPE pg_backup_size_bytes gauge"
    for db in production staging; do
      echo "pg_backup_size_bytes{database=\"$db\"} $(stat -c %s "$dir/hourly/$db-$stamp.dump")"
    done
  } > "$metrics/pg_backup.prom.tmp"
  mv "$metrics/pg_backup.prom.tmp" "$metrics/pg_backup.prom"
fi
