# Restore

How a member puts a database back from a dump. This is one of the five process documents (p. 8). Every restore has to be done by at least two different members before the demo, and the work log shows who did it (p. 6).

The bastion takes a `pg_dump` of `production` and of `staging` every hour and keeps it on the backups volume (`bastion/backup/README.md`, #30). Hourly dumps stay two days in `hourly/`, and the first dump of each day stays a week in `daily/`. A restore uses the newest dump and loses at most the last hour of reports. The reports that came in after the dump are still in RabbitMQ only if tracker had not taken them yet. The rest are lost with the database, back to the time of the dump.

You need SSH to the bastion and your own certificate for the cluster. `docs/access.md` says how to open the tunnel and set `KUBECONFIG`. Keep the tunnel open while you restore. On Windows use Git Bash, not PowerShell, which damages the dump on its way through the pipe. The restore commands are the ones in `bastion/backup/README.md`, Restore. The count shows that the rows came back before `restore_check` is dropped.

## How long it takes

About 5 seconds for the 7 MB dump of 307,610 reports, measured on 13 December from a laptop on the campus network. Finding the dump and typing the commands takes longer than the restore. It grows with the number of reports, so a full week of them takes longer. That is not measured yet.

| Date | Who | What came back |
|---|---|---|
| 4 December | Umut | A test table of 50,000 rows, into an empty database, with the same rows and the same checksum |
| 13 December | Barış | `production-20261213T0005Z.dump` into `restore_check`: 307,610 reports and 623 ships, the same as in `production` |
| 13 December | Umut | `production-20261213T0105Z.dump` into `restore_check`: the same numbers again, in 4.3 s |

## Try a dump

The newest dump of `production` is restored into a new database, `restore_check`. `production` and `staging` are left as they are. `positions` is the table of reports. Drop `restore_check` when the count looks right. `time` prints how long the restore took.

```
primary=$(kubectl -n data get cluster pg -o jsonpath='{.status.currentPrimary}')
time (ssh ubuntu@193.40.156.144 'sudo sh -c "cat \"\$(ls -1t /srv/backups/postgres/hourly/production-*.dump | head -1)\""' |
  kubectl -n data exec -i "$primary" -c postgres -- sh -c 'createdb restore_check && pg_restore --no-owner --exit-on-error --dbname=restore_check')
kubectl -n data exec "$primary" -c postgres -- psql -d restore_check -c 'SELECT count(*) FROM positions'
kubectl -n data exec "$primary" -c postgres -- dropdb restore_check
```

`pg_restore` runs as the superuser inside the primary. `--no-owner` leaves the objects in `restore_check` owned by that superuser, which is enough for a count.

## When the data was lost

Stop tracker and watch in that environment first, so nothing writes during the restore. ingest keeps publishing into RabbitMQ. Note the replica count of each deployment, scale both to 0, and put the same counts back at the end.

For `production`, `<time>` is the stamp in the dump's name. Take it from `ls -1t /srv/backups/postgres/hourly/production-*.dump | head -1` on the bastion. For an older day, use the file of that day in `daily/`.

```
primary=$(kubectl -n data get cluster pg -o jsonpath='{.status.currentPrimary}')
kubectl -n production get deploy tracker watch
kubectl -n production scale deployment tracker watch --replicas=0
ssh ubuntu@193.40.156.144 'sudo sh -c "cat /srv/backups/postgres/hourly/production-<time>.dump"' |
  kubectl -n data exec -i "$primary" -c postgres -- pg_restore --clean --if-exists --no-owner --role=tracker_production --exit-on-error --dbname=production
kubectl -n production scale deployment tracker watch --replicas=<as before>
```

`--clean` drops each object before it is made again. `--role` makes `tracker_production` the owner of what comes back. watch only reads, through `pg_read_all_data`, so it sees the restored tables.

For `staging`, use the namespace `staging`, a `staging-<time>.dump`, `--role=tracker_staging` and `--dbname=staging`.

Write the restore in `WORKLOG.md`: which dump, which database, and the count from `positions`.
