# Finland AIS Tracker

A live map of the ships in Finnish waters and the Baltic Sea, fed by the AIS position reports that Finland publishes through Digitraffic. It keeps running under load, through deploys, and while its own machines are hard-rebooted.

It is the team project of team rebased for ITI8801 Cloud Architectures and DevOps at TalTech, autumn 2026. The app itself stays small on purpose: the work went into running it.

> **Status.** The system ran on TalTech's ETAIS cloud until the project closed on 31 December 2026, so the addresses in the documents no longer answer. Each folder here was its own repository; this one holds all five with their full history, and their tags carry the service's name, like `watch/v1.2.0`. Issue and merge request numbers such as `#52` and `!7` refer to the team's GitLab at TalTech, which is not public. The pipelines in the `.gitlab-ci.yml` files ran there.

## The idea

Large ships carry a radio that keeps sending their ID, position and speed. This system is called AIS. Coast stations pick up these messages, and Finland publishes them for free through [Digitraffic](https://digitraffic.fi/en/marine-traffic).

The Ship Tracker takes in these position reports, saves each one once and shows every ship on a map. From 21 December the reports came from the live Digitraffic feed, about 30 a second. A 13 hour recording of the same feed, replayed at a stated rate, was the load for the tests.

## Architecture

![Ship Tracker architecture](infra/docs/architecture.svg)

A report comes in through the app address and Traefik. `ingest` puts it on RabbitMQ, `tracker` saves it once in PostgreSQL, and `watch` shows it on the map. The app address is a floating IP that a watcher on the bastion moves to a healthy machine. RabbitMQ keeps three copies and PostgreSQL two, so any one machine can be hard-rebooted without losing a report. The bastion holds SSH access, monitoring, the backups and the load generator.

## What we showed

- **Load.** The stated load is 50 writes and 20 reads a second. In 30 minutes at 50 writes and 15 minutes at 100, run against production, every write was accepted at the first try and saved exactly once.
- **A hard reboot of any one machine.** No report is lost. The app address moves to a healthy machine in about 5 seconds. In the hardest case, the machine with the database's primary, reports were refused for about 15 seconds and all were caught up after 31.
- **Deploys and schema changes under load.** Two releases of tracker added a column each while 50 reports a second came in, with no retry and no error. A migration only adds, so the version before keeps working with the new schema.
- **Backups.** An hourly `pg_dump` to a disk of its own. A restore was tested: 307,610 reports came back in 4.3 seconds.
- **Monitoring.** The SLO is 99.9 % of test reports accepted within one second over seven days. Alerts went to Discord, including one for a live feed that stops.
- **Cost.** 26.50 euros a month for what we asked for, of which about half was used.

The numbers, with how each was measured, are in [infra/docs/decisions.md](infra/docs/decisions.md).

## The folders

| Folder | What it holds |
|---|---|
| [infra/](infra) | Terraform for the cloud project, the k3s cluster, the bastion (monitoring, backups, the watcher that moves the app address), the shared CI, the decisions and the work log |
| [ingest/](ingest) | The public write API. It checks a report and puts it on RabbitMQ |
| [tracker/](tracker) | Takes reports off the queue and saves each one once. It owns the database schema and its migrations |
| [watch/](watch) | The map page and the read API |
| [loadgen/](loadgen) | Replays the recording at a stated rate, reads from watch, checks that every accepted report was saved, and forwards the live feed (`loadgen live`) |

Each service had its own pipeline: a merge to main deployed to staging, and a tag to production.

## Built with

Python and FastAPI, RabbitMQ with quorum queues, PostgreSQL with CloudNativePG, k3s with embedded etcd, Traefik and cert-manager, Terraform, Prometheus, Loki, Grafana and Alertmanager, and GitLab CI.

## Try the map

The map runs on its own with 200 made-up ships, without a database:

```
cd watch
python -m venv .venv
.venv/bin/pip install -r requirements.txt
WATCH_DEMO=1 .venv/bin/python -m watch
```

Then open http://localhost:8080. On Windows the paths are `.venv\Scripts\...`. [watch/README.md](watch/README.md) says how to run it with real reports.

## Read more

- [infra/docs/decisions.md](infra/docs/decisions.md): every decision, with its reason and sources
- [infra/WORKLOG.md](infra/WORKLOG.md): who did what, and when
- [infra/docs/deploy.md](infra/docs/deploy.md), [restore.md](infra/docs/restore.md), [on-call.md](infra/docs/on-call.md) and [access.md](infra/docs/access.md): how we deployed, restored, answered alerts and gave access
- [infra/docs/post-mortem.md](infra/docs/post-mortem.md) and [cost.md](infra/docs/cost.md)

## Team

Nikolai Kester, Anastassija Rõžko, Barış Can Ünal and Umut Dinçer Yananer. Nikolai built the map, Anastassija ingest and Barış tracker. Umut built the cluster, the pipelines and the operations. We reviewed each other's work.

Position data: Fintraffic / digitraffic.fi, license CC 4.0 BY.
