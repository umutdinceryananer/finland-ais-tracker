# iti8801-rebased-ingest

The public write API of the Ship Tracker. It checks each ship position report and puts it on the queue.

The Ship Tracker is the ITI8801 Cloud Architectures and DevOps team project of team rebased, Nikolai Kester, Anastassija Rõžko, Barış Can Ünal and Umut Dinçer Yananer.

## The idea

Large ships carry a radio that keeps sending their ID, position and speed. This system is called AIS. Coast stations pick up these messages, and Finland publishes them for free through [Digitraffic](https://digitraffic.fi/en/marine-traffic).

The Ship Tracker takes in these position reports, saves each one once and shows every ship on a live map of the Baltic Sea. For now the reports come from a recording. The live feed, and marks for ships that go silent or move slowly inside a watch area, are planned but not built yet.

The app itself stays small. The course points come from keeping it running under load, through deploys, and while its machines are hard-rebooted.

## Architecture

![Ship Tracker architecture](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra/-/raw/main/docs/architecture.svg)

A report comes in through the app address and Traefik. `ingest` puts it on RabbitMQ, `tracker` saves it once in PostgreSQL, and `watch` shows it on the map. The app address is a floating IP that a watcher on the bastion moves to a healthy machine, RabbitMQ keeps three copies and PostgreSQL two, so any one machine can be hard-rebooted without losing a report. The bastion holds SSH access, monitoring, the backups and the load generator.

## Repos

| Repo | What it holds |
|---|---|
| [infra](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra) | Terraform, cluster setup, the work log, the process documents, milestones and issues |
| [ingest](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-ingest) | The public write API |
| [tracker](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-tracker) | Saves each report once |
| [watch](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-watch) | Map page and read API |
| [loadgen](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-loadgen) | Load generator |

Each service has its own pipeline and deployment, and is changed and deployed on its own.

## Key decisions

| Topic | Decision |
|---|---|
| Language | Python with FastAPI. Go only where it is really needed |
| Stated load | 50 writes and 20 reads per second. Writes are also tested at 100 |
| Machines | One ETAIS tenant with three k3s servers and a bastion, each 2 vCPU and 4 GB |
| Queue | RabbitMQ with quorum queues, three copies |
| Database | PostgreSQL with CloudNativePG, a primary and a synchronous standby. Positions are to be kept for 7 days, and nothing deletes older ones yet |
| App address | A floating IP on one machine's port. When that machine stops answering, a watcher on the bastion moves it to a healthy machine. HTTPS on port 8443 on a name under yananer.dev with Let's Encrypt, because TalTech blocks 80 and 443 |
| Access | SSH only through the bastion, from TalTech, the VPN and our homes |
| Monitoring | Prometheus, Loki, Grafana and Alertmanager on the bastion. Alerts go to Discord |
| Backups | An hourly `pg_dump` to a separate volume on the bastion |
| Delivery | GitLab pipelines and container registry. A merge to main deploys to staging, a tag deploys to production |

The full list, with the reasons and the sources, is in [docs/decisions.md](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra/-/blob/main/docs/decisions.md).

## How we work

Milestones and issues for all five repos live in the [infra repo](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra/-/milestones). Pick an issue, and add a line to the work log for every piece of work.

## Run it locally

You need Python 3.11 or newer and Docker.

```
docker compose up -d                      # RabbitMQ on localhost:5672, UI on http://localhost:15672 (guest / guest)

python -m venv .venv
source .venv/bin/activate                 # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt

uvicorn app.main:app --port 8000
```

Send a report:

```
curl -i -X POST localhost:8000/v1/reports \
  -H 'Content-Type: application/json' \
  -d '{"mmsi": 230123456, "source": "recording", "time": 1730800000, "lat": 59.95, "lon": 24.9, "sog": 11.2, "cog": 90.5, "heading": 511}'
```

Expected: `HTTP/1.1 202 Accepted` and `{"status":"accepted","id":"230123456:1730800000"}`. The message is now in the queue `ais.reports`, visible in the management UI under Queues.

To see the 503 path, stop RabbitMQ with `docker compose stop` and send the report again. Start it again and the next request works without restarting the service.

## Report format

The fields follow a Digitraffic `vessels-v2/<mmsi>/location` message, so the load generator can replay a recording as it is, adding the `mmsi` from the topic.

| Field | Required | Meaning |
|---|---|---|
| `mmsi` | yes | 9-digit ship ID |
| `source` | yes | where the report comes from: `recording` or `live` |
| `time` | yes | when the position was measured, epoch seconds |
| `lat`, `lon` | yes | position in degrees |
| `sog` | no | speed over ground, knots |
| `cog` | no | course over ground, degrees (360 = not available) |
| `heading` | no | true heading, degrees (511 = not available) |
| `navStat`, `rot`, `posAcc`, `raim` | no | passed on as they are |

Other fields are ignored.

## What goes on the queue

- exchange `ais.reports` (direct, durable), routing key `report`
- queue `ais.reports`, a quorum queue
- persistent messages, JSON body, `message_id` = `<MMSI>:<time>`

`tracker` reads this queue.

## Settings

| Variable | Default |
|---|---|
| `RABBITMQ_URL` | `amqp://guest:guest@localhost:5672/` |
| `CONFIRM_TIMEOUT_SECONDS` | `5` |

## Other endpoints

- `GET /healthz` answers `200` when the process is up. It does not check RabbitMQ.
- `GET /docs` is the interactive API page.

## Metrics

With `METRICS_PORT` set (the image sets `9090`), Prometheus metrics are served at `/metrics` on that port. Traefik does not pass this port on. The agent in the cluster reads the container port named `metrics`.

| Metric | Labels | Meaning |
|---|---|---|
| `http_requests_total` | `method`, `path`, `status` | Requests answered. `path` is the route (`/v1/reports`), and `/healthz` is not counted |
| `http_request_duration_seconds` | `method`, `path` | Time from a request's arrival to the end of its answer |

The two names and labels are the same as in watch, so one dashboard shows both. The dashboard of ingest is `bastion/monitoring/grafana/dashboards/ingest.json` in the infra repo.

## Follow one report by its id

A report sent with the header `X-Request-Id` gets one log line in ingest and one in tracker, both with that id (infra #37). Other reports get no line, because at 50 a second that would fill the logs. The id may have letters, digits, `-` and `_`, at most 64 of them. Any other id is answered with `400`. ingest sends the id back in the same header.

```
now=$(date +%s)
curl -i -H 'X-Request-Id: demo-1' -H 'Content-Type: application/json' \
  -d '{"mmsi": 230999999, "time": '$now', "lat": 59.44, "lon": 24.75, "source": "live"}' \
  https://ships.yananer.dev:8443/v1/reports
```

Then in Grafana, Explore, Loki: `{namespace="production"} |= "demo-1"` shows the line of ingest, `request demo-1: report 230999999:<now> accepted`, and the line of tracker, `request demo-1: report 230999999:<now> saved`. Sent a second time with the same `now`, tracker says that the report was there already and was not saved again. watch shows the position at https://ships.yananer.dev:8443/v1/ships/230999999/track.

Do not send a time in the future. The map compares every ship with the newest report, so one report from next month shows all other ships as silent until then.

## Tests

```
pytest
```

The tests replace RabbitMQ with a fake, so they need no Docker.

`tests/test_contract.py` checks the API against its OpenAPI schema with Schemathesis (infra #51). FastAPI writes the schema from `app/models.py`; with the service running it is at http://localhost:8000/openapi.json. Schemathesis makes up a few hundred requests from it and checks every answer: no 5xx, only status codes that the schema names, and a body in the schema's shape. So a new answer of the API goes into the schema too (`responses=` on the route), or this test fails.

## In the cluster

ingest is built and deployed by the shared pipeline of [infra `ci/`](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra/-/tree/main/ci): a merge to main deploys to staging, and a tag that starts with `v` deploys that commit to production ([deploy.md](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra/-/blob/main/docs/deploy.md)). `deploy/` holds what is deployed. Staging runs one pod. Production runs two pods on two different machines, so that reports are still taken while one machine is hard-rebooted.

Traefik sends two paths on the app address to ingest: `POST /v1/reports` and `GET /healthz`. The address is `https://ships.yananer.dev:8443` in production and `https://staging.ships.yananer.dev:8443` in staging, and both open only from TalTech's network, which the security group in [infra `terraform/access.tf`](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra/-/blob/main/terraform/access.tf) sees to. `/docs` is not served there.

```
curl -i -X POST https://staging.ships.yananer.dev:8443/v1/reports \
  -H 'Content-Type: application/json' \
  -d '{"mmsi": 230123456, "source": "recording", "time": 1730800000, "lat": 59.95, "lon": 24.9}'
```

ingest reads `RABBITMQ_URL` from the Secret `rabbitmq` of its namespace. That is the namespace's own RabbitMQ vhost with its user. A pod is ready as soon as it answers `/healthz`, also while RabbitMQ is away. It then answers 503, and the sender tries again. When the machine of the RabbitMQ that ingest is connected to dies, the next report gets no confirm, and ingest gives that connection up after 5 s, so the report after it goes over a new connection to another RabbitMQ. A heartbeat catches a silent connection after 18 s at the latest (`app/broker.py`).

In the image uvicorn writes no line for each request, because at 50 reports a second that would fill the logs. A report that could not be published is still logged.

Data source for the feed: Fintraffic / digitraffic.fi, license CC 4.0 BY
