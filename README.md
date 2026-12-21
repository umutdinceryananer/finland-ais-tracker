# iti8801-rebased-loadgen

The load generator of the Ship Tracker. It replays the Digitraffic recording at a stated rate and reads from watch at the same time.

The Ship Tracker is the ITI8801 Cloud Architectures and DevOps team project of team rebased, Nikolai Kester, Anastassija Rõžko, Barış Can Ünal and Umut Dinçer Yananer.

## The idea

Large ships carry a radio that keeps sending their ID, position and speed. This system is called AIS. Coast stations pick up these messages, and Finland publishes them for free through [Digitraffic](https://digitraffic.fi/en/marine-traffic).

The Ship Tracker takes in these position reports, saves each one once and shows every ship on a live map of the Baltic Sea. The reports come from the live feed, through `loadgen live`, and from a recording, which the load generator replays at a stated rate. Marks for ships that go silent or move slowly inside a watch area are planned but not built yet.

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

## How to run it

You need Python 3.11 or newer and the recording, the folder with the `ais-*.tsv.gz` parts. It is 57 MB and stays out of git, ask Umut for it.

```
python -m venv .venv
.venv\Scripts\activate          # Linux and macOS: source .venv/bin/activate
pip install -r requirements.txt

python -m loadgen <recording folder> --url http://localhost:8000 --read-url http://localhost:8001
```

It first asks ingest's `/healthz`, and stops if that does not answer 200. Then it sends 50 position reports a second to `POST /v1/reports` and 20 reads a second to watch, the stated load (p. 3), and prints two lines every 10 seconds, the writes and the reads of those 10 seconds:

```
   1:30  sent 4500  accepted 4500 (50.0/s)  retries 0  rejected 0  waiting 1  behind 0.0 s  paused 0 s
       reads 200 (20.0/s)  ok 200  errors 0  skipped 0  p50 28 ms  p95 495 ms  max 885 ms
```

When it stops, it prints the totals of both. `--url` is ingest and `--read-url` is watch; in the cluster both are the app address, so `--read-url` can be left out there. Stop it with Ctrl+C. Other options: `--rate 100` for the higher test rate, `--read-rate` for the reads, 0 for none, `--minutes` and `--limit` to stop early, `--original-time`, and `--out` for where the lists go. `python -m loadgen --help` lists them all.

## How it is deployed

It runs on the bastion and sends to the app address, the way users reach the app, through Traefik on 8443 (infra #28).

- The bastion needs one setup, as root: `ssh ubuntu@193.40.156.144 'sudo sh -s' < deploy/setup-bastion.sh`. It installs Python's `venv`, makes `/opt/loadgen` for the releases and `/srv/loadgen` for the recording and the runs, and adds the command `loadgen`.
- Every merge to main runs the tests and then the job `install` on the deploy runner (`deploy/install.sh`). It builds that commit in a folder of its own, `/opt/loadgen/releases/<commit>-<job>`, with its own virtual environment, and points `/opt/loadgen/current` at it only once it works. A failed install removes its folder and leaves the last release in use, and a retried job builds a new folder instead of replacing the one in use. The three newest releases stay, so going back is pointing `current` at an older one.
- The recording is not in git. It lies in `/srv/loadgen/recording`, copied there by hand with `scp`. Check that the parts arrived whole with `sha256sum`.

To run it, SSH to the bastion and start it from `/srv/loadgen`, so that the lists of the run go to `/srv/loadgen/runs`:

```
cd /srv/loadgen
loadgen recording --url https://ships.yananer.dev:8443
```

Set up on 3 December: the setup ran on the bastion, the install script ran as the deploy runner's user like the job does, and the recording is in place. Since 6 December it has sent the recording to production from there: 30 minutes at 50 reports a second, 15 minutes at 100, and the runs with the hard reboots and the schema change. The results are in infra `docs/decisions.md`.

## What it sends

- Only the `vessels-v2/<mmsi>/location` messages of the recording, 1,806,959 in 13 hours, in recorded order. Metadata and status lines are skipped. So is a line that cannot be read, and the rest of a part that breaks off. The last line of a run counts them as `unreadable`. This recording has none.
- Each message as it was recorded, plus the `mmsi` from the topic and `"source": "recording"`. That is the format ingest takes, see its README. ingest answers a report without a source with 422, and such a report would only land in `rejected.tsv`.
- The recording is moved in time, so that its first report is now. All reports move by the same amount, so the map looks live. The recording averages 39 reports per second, so at 50 per second the replay runs about 1.3 times faster, and the report times run ahead of the clock by about 18 minutes per hour, 9 minutes in the 30 minute run of infra #28. That is accepted: ingest, tracker and watch take a time in the future. `--original-time` sends the times of 5 November instead.
- 10,819 reports in the recording have the same ship and time as an earlier one. They are sent anyway.
  - 4,471 of them also have the same position. They are copies, as if two stations heard one ship, and tracker saves each of them once.
  - 6,348 of them, from 157 ships, have another position. Most are less than 10 m from the earlier one. 295 are from one MMSI, 230991670, that is sent from two places 110 to 118 km apart. These are reports of their own, and tracker saves every one of them. That is why tracker's key is the ship, the time and the position (infra #10). With the ship and the time alone, these reports would be accepted and then lost.

## What it reads

One read starts every 1/20 s (`--read-rate`), in turns:

- `GET /v1/positions`, the latest position of every ship
- `GET /v1/ships/<mmsi>/track`, the track of a ship that was in one of the last 1,000 reports sent, so the ship is there to read

Both paths are options, `--positions-path` and `--track-path`, so they can be changed without touching the code.

A read is counted and never sent again. Reads change nothing, so a failed read is just a failed read, and they need no list like `accepted.tsv`. In the reads line, `ok` counts the 2xx answers, `errors` everything else: another status, no answer within 5 s (`--read-timeout`), or no connection. The latency is that of the `ok` reads of the last 10 seconds. At most 100 reads wait for an answer at once (`--max-reads-in-flight`). A read that would be one more is not started and counted as `skipped`, so a slow watch shows up as latency and skipped reads, not as a pile of open connections.

## What it writes

Each run gets a folder `runs/<UTC start time>/` with two lists:

- `accepted.tsv` holds every report that ingest answered with a 2xx. A report is written as soon as the answer arrives, and the list is pushed to the disk every 10 seconds. The first four columns are the report's key as it was sent, `mmsi`, `time`, `lat` and `lon`. Then come its number in the recording, the number of attempts, and when it was accepted, in epoch milliseconds. After a test, every key in this list must be in the database exactly once. A copy is in the list twice, but in the database once. `loadgen check` tests that, see [How to check a run](#how-to-check-a-run).
- `rejected.tsv` holds the reports that ingest answered with 400, 413 or 422, which means the report itself is wrong. They are not sent again.

## How to check a run

After a run, `loadgen check` compares the run's `accepted.tsv` with tracker's database (infra #28):

- Every accepted report must be a row in `positions`, found by its key: the ship, the time and the position. One that is not there is lost.
- For every ship of the run, the counter in `ship_counts` must be the number of the ship's rows. tracker counts a report in the transaction that saves it. So a counter above the rows means that a report was counted twice, and a counter below them that one was saved without its count.

```
loadgen check runs/<run>
```

```
Run runs/<run>: <n> accepted reports, <n> different ones from <n> ships, against the database staging at localhost:15432
OK: all <n> are in the database, and every ship's counter is the number of its saved reports.
```

It ends with status 0 when both hold, and with 1 otherwise. The lost reports are then listed in `missing.tsv` in the run's folder. Right after a run tracker may still be saving the last reports from the queue. So the check looks again every 5 seconds, for a minute at most (`--wait`), before it calls a report lost.

A report that ingest accepted twice, a copy in the recording or a retry whose first answer got lost, is in the list twice and is one report for the check. The check does not look for rows that are in the database and not in the list. A report whose answer never reached the load generator, as when the run was stopped right then, is saved and not listed, and that is no fault.

**The database's address** comes from the environment variable `DATABASE_URL`. `--database-url` works too, but puts the password on the command line. The check only reads, so the address of watch, which may only read, is enough, and the check sets its own connection to read-only as well. The database answers only inside the cluster. So forward a port first, on a machine with access to the cluster (infra `docs/access.md`):

```
kubectl -n data port-forward svc/pg-r 15432:5432 &
export DATABASE_URL=$(kubectl -n staging get secret postgres-watch -o jsonpath='{.data.DATABASE_URL}' | base64 -d | sed 's/@pg-r\.data\.svc:5432/@localhost:15432/')
loadgen check runs/<run>
```

That is staging. For production, write `production` in place of `staging`. kubectl closes the forwarded port when the check's connection ends, so start it again for the next check.

Tried on 5 December with a made-up run of three reports that were never sent: they came back as three lost reports, with status 1. Since 6 December the real runs against production are checked this way, also the ones with a hard reboot, and no report was lost.

## Retries

A report gets no 2xx when ingest answers with a 5xx, 408, 425 or 429, when the answer times out, or when there is no connection. Then it is sent again with the same body, so with the same key. The first retry comes after 0.5 s, then after 1, 2 and 4 s, and then every 10 s, until ingest accepts the report.

Any other answer, like a redirect, 401 or 404, is about the address or the login, not about the report. While ingest has accepted nothing yet, the run stops at once with status 2 and says which answer it got. After the first accepted report the address is right, so a report is sent again after such an answer too: a Traefik that just started, for example after its machine was hard-rebooted, answers 404 until it knows the Ingresses. A list that cannot be written, for example on a full disk, stops the run at once as well.

While ingest is down, at most 200 reports wait for an answer (`--max-in-flight`), and the replay pauses. `behind` shows how late the next report is. When ingest is back, the waiting reports go through at once, and then the replay goes on at the stated rate instead of catching up in a burst. No report is skipped, the replay just takes longer. `paused` shows how long it waited in total.

Tested on 29 November against ingest from !4 with RabbitMQ in Docker. At 50 per second for 2 minutes, 6,001 reports were accepted and the queue grew by exactly 6,001. RabbitMQ was then stopped during a 3 minute run, for 25 seconds plus 15 seconds to start again. The 200 waiting reports were retried 1,400 times in all, ingest reconnected by itself, and 7,326 reports were accepted while the queue grew by exactly 7,326.

Reads tried on 3 December against stand-ins for ingest and watch, a small Python server that keeps the reports it gets and answers the reads from them. The load generator sent 50 reports and 20 reads a second, steady to one decimal, and every read ended up counted. As the stand-in's answer of all positions grew, it slowed down to a p50 of 3 s, and the load generator showed that as latency, not as more connections. Against the real watch in production, 95 % of the reads were answered within 23 ms in the 30 minute run of 6 December (infra #28).

## Tests

```
pip install -r requirements-dev.txt
pytest
```

The tests fake ingest and watch with httpx, so they need no running services. Only the tests of the two queries of `loadgen check` need a PostgreSQL. Without one they are skipped. They look for the PostgreSQL of tracker's `docker-compose.yml` on `localhost:5433`, or for the one in `TEST_DATABASE_URL`, and work in a schema of their own that they drop again. The pipeline runs them on every push, with a PostgreSQL of its own.

## The live feed

`loadgen live` forwards the live Digitraffic feed to ingest. It subscribes to `vessels-v2/+/location` over MQTT on WebSockets, as `poc/ais-probe` in the infra repo did for the recording, and posts each message as it came, plus the `mmsi` from the topic and `"source": "live"`.

- A report without a 2xx answer is sent again, as in the replay, but for 5 minutes at most (`--give-up`): the feed does not wait. While ingest does not keep up, up to 10,000 reports wait (`--max-waiting`), and then the oldest one is left for each new one. Both are counted, as `given up` and `dropped`.
- It prints a line a minute: connected or not, and how many reports were received, accepted, rejected, sent again, given up and dropped.
- Every 15 s it writes to `--metrics` when ingest last accepted a report, for node_exporter's textfile collector. The alert LiveFeedStopped (infra `bastion/monitoring/alerts.yml`) fires when that is more than 5 minutes ago. The file stays when the bridge crashes, so the alert fires then too. A bridge stopped on purpose takes its file away.

On the bastion it runs as the service `live-bridge@<namespace>`, which `deploy/setup-bastion.sh` installs, with the address in `/etc/live-bridge/<namespace>.env`:

```
sudo systemctl enable --now live-bridge@production
journalctl -u live-bridge@production -f
```

A new release does not reach a running bridge by itself: after a merge, once the job `install` is done, `sudo systemctl restart live-bridge@production`.

Tried on 21 December from the bastion against staging (infra #52): 2,299 reports in 75 s, about 30 a second, from 377 ships, all accepted at the first try, and all in staging's database with `source` = `live` and the ship's status.

The live feed and the replay send the same ships. Both at once give a ship two positions that take turns on the map, because the replay moves the recording to now. During a load test next to the live feed, run the replay with `--original-time`: its reports then have the times of 5 November and do not hide the live position.

Source: Fintraffic / digitraffic.fi, license CC 4.0 BY
