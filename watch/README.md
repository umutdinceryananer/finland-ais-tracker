# iti8801-rebased-watch

The service of the Ship Tracker that serves the map page and the read API.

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

## What watch serves

| Request | Answer |
|---|---|
| `GET /v1/positions` | The latest position of every ship |
| `GET /v1/ships/<mmsi>/track` | One ship's positions up to its newest report |
| `GET /` | The map page. Its files are under `/static/` |

Traefik serves these on the app address: `https://ships.yananer.dev:8443` in production and `https://staging.ships.yananer.dev:8443` in staging. `/healthz` and `/livez` are for Kubernetes and are answered only inside the cluster.

Every answer has the header `X-Request-Id`. A request that brings its own `X-Request-Id` keeps it, and every log line of that request has it.

### The latest positions

```
GET /v1/positions
```

```json
{
  "read_at": 1796436187,
  "ships": [
    {"mmsi": 230111111, "time": 1796436180, "lat": 59.775364, "lon": 24.35533, "sog": 9.2, "cog": 77.6, "heading": 78, "nav_status": 0},
    {"mmsi": 276222222, "time": 1796436121, "lat": 59.543409, "lon": 23.164838, "sog": null, "cog": null, "heading": null, "nav_status": null}
  ]
}
```

| Field | Meaning |
|---|---|
| `read_at` | When watch read these positions from the database, in seconds since 1970 |
| `mmsi` | The ship's ID |
| `time` | The time of the ship's report, in seconds since 1970 |
| `lat`, `lon` | The position in degrees |
| `sog` | The speed in knots, or `null`. 102.3 is AIS's number for a speed that the ship does not know |
| `cog` | The course in degrees, or `null`. 360 means not known |
| `heading` | Where the bow points in degrees, or `null` |
| `nav_status` | What the ship says it is doing, in AIS's numbers: 0 is under way, 1 at anchor, 5 moored. `null` if it did not say. Only in this answer, not in a track. It comes from tracker's column `nav_status`, so tracker has to be deployed with that migration before this version of watch |

watch holds this answer in memory and reads it again from the database every 2 seconds. So the answer is a few seconds old at most, and it costs the same however many ask. While the database does not answer, as during a failover, watch goes on giving the positions it has, and `read_at` stops moving.

A ship stays in the list with its last position after it goes silent. To tell how old a position is, compare its `time` with the newest `time` in the list and not with the clock: the reports of a replayed recording run ahead of the clock ([loadgen](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-loadgen)).

### One ship's track

```
GET /v1/ships/230111111/track?minutes=30
```

```json
{
  "mmsi": 230111111,
  "positions": [
    {"time": 1796434380, "lat": 59.741203, "lon": 24.201877, "sog": 9.1, "cog": 77.2, "heading": 78},
    {"time": 1796436180, "lat": 59.775364, "lon": 24.35533, "sog": 9.2, "cog": 77.6, "heading": 78}
  ]
}
```

- The positions are in the order of their time, the oldest first.
- `minutes` is 1 to 1440 and 60 if left out. It counts back from the ship's own newest report, so a ship that went silent an hour ago still has a track.
- At most 5,000 positions come back. If the ship has more in that time, they are the newest ones.
- A ship that watch has never seen has no positions. The answer is an empty list with status 200.
- A number that cannot be an MMSI, or `minutes` outside 1 to 1440, gets status 422.
- A track is read from the database for every request. watch gives up on a connect or a query that takes longer than 1.5 seconds, tries once more on a new connection, and then answers 503 with `Retry-After: 1`.

## How to run it

watch needs Python 3.13, the version in its image, or newer.

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
```

On Linux and macOS the second line is `source .venv/bin/activate`.

**With made-up ships and no database**, which is enough for work on the map page:

```
$env:WATCH_DEMO = "1"
python -m watch
```

That is PowerShell. In bash it is `WATCH_DEMO=1 python -m watch`. Then open http://localhost:8080 for the page, http://localhost:8080/v1/positions for the positions and http://localhost:8080/docs for a page that tries each request. 200 ships sail up and down the Gulf of Finland, 20 of them lie at anchor or moored, and each has a track.

**With real reports**, start the PostgreSQL and the RabbitMQ of the [tracker](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-tracker) repo with its `docker compose up -d`, run tracker so that it makes its tables, and then `python -m watch`. watch reads tracker's database on `localhost:5433` unless `DATABASE_URL` says otherwise. It only reads: the tables are tracker's.

### Settings

All settings come from the environment.

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | the PostgreSQL of tracker's `docker-compose.yml` | The database to read. In the cluster it comes from the Secret `postgres-watch` |
| `WATCH_DEMO` | off | `1` serves made-up ships and uses no database |
| `HOST` | `127.0.0.1` | The address to listen on. The image sets `0.0.0.0` |
| `PORT` | `8080` | The port of the API and the page |
| `METRICS_PORT` | `0`, which is off | The port of `/metrics`. The image sets `9090` |
| `REFRESH_SECONDS` | `2` | How often the latest positions are read from the database |
| `DB_TIMEOUT_SECONDS` | `1.5` | How long a connect or a query may take |
| `DB_CONNECTIONS` | `2` | Connections for the tracks. One more reads the latest positions |
| `LOG_LEVEL` | `INFO` | |

### Tests

```
pytest
```

The tests of the two queries need a PostgreSQL that they may fill and empty. Without one they are skipped, and the rest still runs. To run them against the PostgreSQL of tracker's `docker-compose.yml`, give them a database of their own, because they drop the tables `positions` and `ship_counts`:

```
docker compose exec postgres createdb -U postgres watch_test
$env:TEST_DATABASE_URL = "postgresql://postgres:tracker@localhost:5433/watch_test"
pytest
```

The first line runs in the tracker repo. The pipeline runs all tests on every push, with a PostgreSQL of its own.

`tests/test_contract.py` checks the API against its OpenAPI schema with Schemathesis (infra #51). FastAPI writes the schema from the models in `watch/app.py`; with watch running it is at http://localhost:8080/openapi.json. Schemathesis makes up a few hundred requests from it and checks every answer: no 5xx, only status codes that the schema names, and a body in the schema's shape. So a new answer of the API goes into the schema too (`responses=` on the route), or this test fails.

## In the cluster

watch is built and deployed by the shared pipeline of [infra `ci/`](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra/-/tree/main/ci): a merge to main deploys to staging, and a tag that starts with `v` deploys that commit to production ([deploy.md](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra/-/blob/main/docs/deploy.md)). `deploy/` holds what is deployed. Staging runs one pod. Production runs two pods on two different machines, so that one machine can be hard-rebooted.

watch reads the database of its namespace as a role that may only read, through the address of both PostgreSQL instances. It can be deployed before tracker: until tracker has made its tables, watch answers with no ships.

**Metrics** are on port 9090 of the pod, at `/metrics`. Prometheus on the bastion gets them from the agent in the cluster.

| Metric | Meaning |
|---|---|
| `http_requests_total` | Requests answered, with the labels `method`, `path` and `status`. `path` is the route, like `/v1/ships/{mmsi}/track` |
| `http_request_duration_seconds` | How long the answers took, as a histogram with the labels `method` and `path` |
| `watch_ships` | Ships in the latest positions |
| `watch_positions_read_timestamp_seconds` | When watch last read the latest positions. `time()` minus this is their age. It grows while the database does not answer |
| `watch_positions_read_duration_seconds` | How long a read of the latest positions took |
| `watch_positions_read_failures_total` | Reads of the latest positions that failed |
| `watch_newest_report_timestamp_seconds` | The time of the newest report that watch has seen. It moves as long as reports arrive all the way from ingest |

The health checks of Kubernetes are not counted.

**Logs** are JSON, one line for each request and each event, and Loki keeps them. In Grafana, Explore, Loki:

```
{namespace="production", app="watch"} | json | status >= 500
```

A line of a request has `request_id`, `method`, `path`, `route`, `status` and `duration_ms`.

## The map page

`GET /` is a map of the Baltic Sea with every ship of `/v1/positions` as a dot. It is plain HTML and JavaScript with no build step: `watch/static/index.html`, with its script `map.js` and its style `map.css` next to it, served under `/static/`. Work on it with the made-up ships of `WATCH_DEMO=1`.

- Every 2 seconds the page asks `/v1/positions`. A ship that is already on the map moves; the dots are drawn on a canvas, which keeps a recording of 750 ships smooth. On the first answer with ships the map moves to the ships in the Baltic. A few ships report from far inland in Russia. They are on the map too, but the first view leaves them out, because fitting them in would make the Baltic small (infra #49). Before that it shows the Gulf of Finland.
- A hover over a ship shows its MMSI, speed, course and the time of its report. Ships whose report is more than 10 minutes older than the newest report in the answer are grey. Times are compared with the newest report and never with the browser's clock, because a replayed recording runs ahead of it.
- From zoom 9 on, a ship that lies still has a sign beside its dot: an anchor for a ship at anchor, a ship at a quay for one that is moored in port. A legend in the corner names them. The ship says so itself (`nav_status`). The crew sets that by hand and may forget it, so a ship that does 2 knots or more gets no sign, and one that lies still and says it is under way gets none either. A ship that does not know its speed has a question mark, unless it says it is at anchor or moored, and the hover says "not reported" instead of 102.3 knots.
- A click on a ship asks `/v1/ships/<mmsi>/track` and draws its last hour as a line, which then grows with the ship's new reports. A click on another ship replaces the line.
- When `read_at` stands still for 10 seconds, or a request fails or takes longer than 5 seconds, the line at the top turns red and says so, and the ships stay where they were last seen. This is what the demo shows while the database fails over.

**Leaflet** 1.9.4 comes from [unpkg](https://unpkg.com/leaflet@1.9.4/dist/), with the version in the address and its hash in `integrity`, so the browser loads only that exact file. To change the version, change both. **The map tiles** come from [OpenStreetMap](https://www.openstreetmap.org/copyright) (`tile.openstreetmap.org`), which asks to be named on the map. The page names it and the source of the reports in the corner of the map.

Source of the reports: Fintraffic / digitraffic.fi, license CC 4.0 BY
