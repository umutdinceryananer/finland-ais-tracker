# backup

Hourly dumps of PostgreSQL on the bastion (#30). p. 7 asks for "a backup on a schedule".

| | |
|---|---|
| What | `pg_dump` of the databases `production` and `staging`, in PostgreSQL's custom format, which `pg_restore` reads |
| When | Every hour at five past, by the systemd timer `pg-backup.timer`. A dump missed while the bastion was off runs when it is back |
| Where | `/srv/backups/postgres` on the bastion's volume `backups`, 20 GB, its own disk (`terraform/machines.tf`). So a dump is neither on a database machine nor on the bastion's system disk. Hourly dumps stay two days in `hourly/`, and the first dump of each day stays a week in `daily/` |
| How it reaches the database | Through the NodePort 30432 on whichever k3s machine answers first, which leads to the primary (`cluster/postgres/backup.yaml`), as the role `backup`, which may only read. Only the tenant's own machines reach that port |
| Checks | Each dump is read back with `pg_restore --list` before it gets its real name, so a dump under its real name is complete. `last-success` holds the time of the last full run, for the monitoring |
| Password | The role's password is the hidden CI variable `POSTGRES_BACKUP_PASSWORD`, the Secret `pg-backup` in `data`, and `/etc/pg-backup/password` on the bastion, readable only by root. The service gets it as a systemd credential |

Tested on 4 December: a test table of 50,000 rows in `staging` was dumped by the service, restored into an empty database, and came back with the same rows and the same checksum.

## Install

From the `infra` directory, on a network that may SSH to the bastion. First the one-time setup, as root. On the first run it needs the volume's device: `lsblk` shows it as the 20 GB disk without partitions, and its serial is the volume's `backend_id` in the Terraform state. The script formats only a disk that holds nothing.

```
ssh ubuntu@193.40.156.144 'sudo sh -s /dev/sdb' < bastion/backup/setup.sh
```

Then the password. It is in the CI variable, which nobody can read back, so a new one is made: put it into the variable, run `scripts/postgres_users.sh` with it, and write it to the bastion without printing it:

```
printf '%s' "$password" | ssh ubuntu@193.40.156.144 "sudo sh -c 'umask 077 && cat > /etc/pg-backup/password'"
```

Then the script and the timer. The same commands install a new version:

```
scp bastion/backup/pg-backup.sh bastion/backup/pg-backup.service bastion/backup/pg-backup.timer ubuntu@193.40.156.144:/tmp/
ssh ubuntu@193.40.156.144 'sudo install -D -m 755 /tmp/pg-backup.sh /usr/local/lib/pg-backup/pg-backup.sh &&
  sudo install -m 644 /tmp/pg-backup.service /tmp/pg-backup.timer /etc/systemd/system/ &&
  rm /tmp/pg-backup.sh /tmp/pg-backup.service /tmp/pg-backup.timer &&
  sudo systemctl daemon-reload && sudo systemctl enable --now pg-backup.timer'
```

## Check

```
ssh ubuntu@193.40.156.144 'systemctl list-timers pg-backup.timer; journalctl -u pg-backup -n 10 --no-pager; sudo ls -lh /srv/backups/postgres/hourly'
```

A dump by hand, outside the hour: `sudo systemctl start pg-backup`.

## Restore

A dump goes back through the superuser inside the primary. To try one without touching anything, restore it into a new database and drop that afterwards. With the cluster tunnel open:

```
primary=$(kubectl -n data get cluster pg -o jsonpath='{.status.currentPrimary}')
ssh ubuntu@193.40.156.144 'sudo sh -c "cat \"\$(ls -1t /srv/backups/postgres/hourly/production-*.dump | head -1)\""' |
  kubectl -n data exec -i "$primary" -c postgres -- sh -c 'createdb restore_check && pg_restore --no-owner --exit-on-error --dbname=restore_check'
kubectl -n data exec "$primary" -c postgres -- dropdb restore_check
```

To put a database back after its data was lost, stop tracker and watch in that environment first, so that nothing writes meanwhile, then restore over the database. `--clean` drops each object before it is made again, and `--role` makes tracker's role the owner of what comes back:

```
kubectl -n production scale deployment tracker watch --replicas=0
ssh ubuntu@193.40.156.144 'sudo sh -c "cat /srv/backups/postgres/hourly/production-<time>.dump"' |
  kubectl -n data exec -i "$primary" -c postgres -- pg_restore --clean --if-exists --no-owner --role=tracker_production --exit-on-error --dbname=production
kubectl -n production scale deployment tracker watch --replicas=<as before>
```

The reports that came in after the dump are still in RabbitMQ only if tracker had not taken them yet. The rest are lost with the database, back to the time of the dump, at most an hour.
