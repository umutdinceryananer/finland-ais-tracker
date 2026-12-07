# iti8801-rebased-tracker

The service of the Ship Tracker that reads reports from the queue, saves each one once and finds events.

The Ship Tracker is the ITI8801 Cloud Architectures and DevOps team project of team rebased, Nikolai Kester, Anastassija Rõžko, Barış Can Ünal and Umut Dinçer Yananer.

## The idea

Large ships carry a radio that keeps sending their ID, position and speed. This system is called AIS. Coast stations pick up these messages, and Finland publishes them for free through [Digitraffic](https://digitraffic.fi/en/marine-traffic).

The Ship Tracker takes in these position reports, saves each one once and shows every ship on a live map of the Baltic Sea. It also marks two events, a ship that goes silent for a long time and a ship that moves slowly inside a watch area.

The app itself stays small. The course points come from keeping it running under load, through deploys, and while its machines are hard-rebooted.

## Architecture

![Ship Tracker architecture](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra/-/raw/main/docs/architecture.svg)

A report comes in through the app address and Traefik. `ingest` puts it on RabbitMQ, `tracker` saves it once in PostgreSQL, and `watch` shows it on the map. The app address is a floating IP that a watcher on the bastion moves to a healthy machine, RabbitMQ keeps three copies and PostgreSQL two, so any one machine can be hard-rebooted without losing a report. The bastion holds SSH access, monitoring, the backups and the load generator.

## Repos

| Repo | What it holds |
|---|---|
| [infra](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra) | Terraform, cluster setup, the work log, the process documents, milestones and issues |
| [ingest](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-ingest) | The public write API |
| [tracker](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-tracker) | Saves each report once and finds events |
| [watch](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-watch) | Map page, read API and watch areas |
| [loadgen](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-loadgen) | Load generator and live bridge |

Each service has its own pipeline and deployment, and is changed and deployed on its own.

## Key decisions

| Topic | Decision |
|---|---|
| Language | Python with FastAPI. Go only where it is really needed |
| Stated load | 50 writes and 20 reads per second. Writes are also tested at 100 |
| Machines | One ETAIS tenant with three k3s servers and a bastion, each 2 vCPU and 4 GB |
| Queue | RabbitMQ with quorum queues, three copies |
| Database | PostgreSQL with CloudNativePG, a primary and a synchronous standby. Positions are kept for 7 days |
| App address | A floating IP on one machine's port. When that machine stops answering, a watcher on the bastion moves it to a healthy machine. HTTPS on port 8443 on a name under yananer.dev with Let's Encrypt, because TalTech blocks 80 and 443 |
| Access | SSH only through the bastion, from TalTech, the VPN and our homes |
| Monitoring | Prometheus, Loki, Grafana and Alertmanager on the bastion. Alerts go to Discord |
| Backups | An hourly `pg_dump` to a separate volume on the bastion |
| Delivery | GitLab pipelines and container registry. A merge to main deploys to staging, a tag deploys to production |

The full list, with the reasons and the sources, is in [docs/decisions.md](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra/-/blob/main/docs/decisions.md).

## How we work

Milestones and issues for all five repos live in the [infra repo](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra/-/milestones). Pick an issue, and add a line to the work log for every piece of work.

## How to run it

You need Python 3.13, the version in its image, or newer, and Docker. tracker reads the `ais.reports` queue and writes to PostgreSQL. ingest does not have to be running. PostgreSQL is published on port 5433, so a database already installed on 5432 is left alone.

```
docker compose up -d --wait            # RabbitMQ on localhost:5672, PostgreSQL on localhost:5433

python -m venv .venv
source .venv/bin/activate               # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt

python -m tracker
```

On startup it applies the SQL files in `migrations/` that the database does not have yet, so the first start makes the tables. Leave it running. `python -m tracker.migrate` applies them and stops. The cluster runs that before each deploy, see [In the cluster](#in-the-cluster).

A message is acknowledged only after the position and the per-ship counter are committed. If PostgreSQL fails, the message is not acknowledged and RabbitMQ delivers it again. The same report a second time does not add a row and does not increase the counter. The key is MMSI, time, latitude and longitude, so two positions for one ship at the same second are both kept. watch reads these column names. `source` says where a report came from, `recording` or `live`.

Send the same report twice. Start tracker first, so the exchange exists, then publish this JSON twice to the exchange `ais.reports` with routing key `report`. The management UI is at http://localhost:15672 (guest / guest).

```
{"mmsi": 230123456, "time": 1730800000, "lat": 59.95, "lon": 24.9, "sog": 11.2, "cog": 90.5, "heading": 511}
```

Start tracker with `LOG_LEVEL=DEBUG` and the log shows `saved` once and `duplicate` once. On Windows: `$env:LOG_LEVEL="DEBUG"; python -m tracker`. The same check through the queue:

```
pytest
```

`pytest` empties the local `ais.reports` queue before it publishes. Then:

```
docker compose exec postgres psql -U postgres -c "SELECT count(*) FROM positions WHERE mmsi = 230123456"
docker compose exec postgres psql -U postgres -c "SELECT reports FROM ship_counts WHERE mmsi = 230123456"
```

Both answers are 1.

## Settings

| Variable | Default |
|---|---|
| `RABBITMQ_URL` | `amqp://guest:guest@localhost:5672/` |
| `DATABASE_URL` | `postgresql://postgres:tracker@localhost:5433/postgres` |
| `PREFETCH` | `50` |
| `DB_POOL_SIZE` | `5` |
| `RETRY_SECONDS` | `1` |
| `LOG_LEVEL` | `INFO` |
| `MIGRATE_ON_START` | `1` |

With `MIGRATE_ON_START=0` tracker does not apply the migrations when it starts. The image sets that, because in the cluster a Job applies them.

The queue is the one ingest declares: exchange `ais.reports` (direct, durable), routing key `report`, quorum queue `ais.reports`, persistent JSON. `message_id` may be `<mmsi>:<time>`. That id leaves the position out, so tracker does not use it as the key.

A query or a new connection gives up after 10 seconds. The message then goes back on the queue. `saved` and `duplicate` are written at DEBUG, so the usual log stays quiet at 50 reports a second.

## Tests

```
pytest
```

Without the containers of `docker compose up -d --wait`, the tests that need them are skipped. The others check that a bad message is dropped and that a database failure is not acknowledged.

| Tests | Need | Check |
|---|---|---|
| `tests/test_database.py` | PostgreSQL | A report that comes twice is saved once. The row has the columns that watch reads. The migrations apply once, also when two start at the same time |
| `tests/test_save_once.py` | RabbitMQ and PostgreSQL | The same reports through a real queue |

The pipeline runs `pytest` on every push, with a PostgreSQL of its own and no RabbitMQ. So the tests through a real queue run only on a laptop. In the pipeline a database that does not answer fails the tests; it does not skip them.

## In the cluster

tracker is built and deployed by the shared pipeline of [infra `ci/`](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra/-/tree/main/ci): a merge to main deploys to staging, and a tag that starts with `v` deploys that commit to production ([deploy.md](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra/-/blob/main/docs/deploy.md)). `deploy/` holds what is deployed. Staging runs one pod. Production runs two pods on two different machines, so that reports keep being saved while one machine is hard-rebooted. Both pods read the same queue, and a report that reaches both is saved once.

tracker reads `RABBITMQ_URL` and `DATABASE_URL` from the Secrets `rabbitmq` and `postgres-tracker` of its namespace. It writes through the address of the primary, as the role that owns the database. One pod opens at most 5 connections. The database allows 50 in all, for tracker and watch together.

tracker answers no requests, so it has no Service, and Kubernetes has nothing to ask it. Instead tracker writes a file, `READY_FILE`, once it reads the queue, and Kubernetes looks for that file. A new pod counts after the file has been there for 15 seconds. One that cannot reach RabbitMQ or PostgreSQL gives up after 10 seconds and stops. Such a pod, or one that stops right after its start, as with a wrong password, never gets that far, and the deploy puts the version before back.

### Migrations

Each deploy first runs `python -m tracker.migrate` as the Job `tracker-migrate` (`deploy/migrate/`), with the image of the commit. It applies the files in `migrations/` that the database does not have yet, in the order of their names, each in one transaction. Only after it has succeeded are the pods replaced. If it fails, the deploy stops there and the old pods keep running. A migration waits at most 5 seconds for a table that is in use, by the hourly backup for example, because every write waits behind it. If it fails for that, start the job again. The pods themselves do not migrate: the image sets `MIGRATE_ON_START=0`.

```
kubectl -n staging logs job/tracker-migrate
```

That shows what the last deploy applied.

To change the schema, add a file that sorts after the others, like `002_events.sql`.

- Never change a file that was applied. tracker goes by the name and would not run it again.
- A file is cut into statements at every `;`. So it cannot hold a `;` inside a string or a function body.
- The old pods run on the new schema until the rollout is over, and for good after a rollback, because a rollback does not undo a migration. So expand first and contract in a later deploy (infra `docs/decisions.md`, Schema changes): add a table or a column in one deploy, and remove or rename only when no running version uses the old one.

Source: Fintraffic / digitraffic.fi, license CC 4.0 BY
