# iti8801-rebased-infra

The project home of the Ship Tracker. Terraform, the cluster setup, the work log and the process documents live here, and so do the milestones and issues for all five repos.

The Ship Tracker is the ITI8801 Cloud Architectures and DevOps team project of team rebased, Nikolai Kester, Anastassija Rõžko, Barış Can Ünal and Umut Dinçer Yananer.

## The idea

Large ships carry a radio that keeps sending their ID, position and speed. This system is called AIS. Coast stations pick up these messages, and Finland publishes them for free through [Digitraffic](https://digitraffic.fi/en/marine-traffic).

The Ship Tracker takes in these position reports, saves each one once and shows every ship on a live map of the Baltic Sea. It also marks two events, a ship that goes silent for a long time and a ship that moves slowly inside a watch area.

The app itself stays small. The course points come from keeping it running under load, through deploys, and while its machines are hard-rebooted.

## Architecture

![Ship Tracker architecture](docs/architecture.svg)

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

The full list, with the reasons and the sources, is in [docs/decisions.md](docs/decisions.md).

## How we work

Milestones and issues for all five repos live in the [infra repo](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra/-/milestones). Pick an issue, and add a line to the work log for every piece of work.

## In this repo

- `docs/decisions.md`, every decision with its reason and sources
- `docs/architecture.svg`, the diagram above, exported from the team whiteboard
- `docs/architecture.png`, the same diagram as a picture, for slides
- `docs/project-idea.md`, the first pitch of the idea from 21 November. Where it and `docs/decisions.md` disagree, `docs/decisions.md` is the current one
- `poc/ais-probe/`, the tool that measured the Digitraffic feed on 5 November and made the recording
- `poc/vip-test/`, the tools from the moving app address test on 28 November (#2)
- `scripts/attach_floating_ip.py`, moves the app's floating IP to a machine's port with one Waldur API call
- `terraform/`, the tenant, the four machines with cloud-init, the addresses and the security groups
- `.gitlab-ci.yml`, the Terraform pipeline. A merge request shows the plan, and a merge to main applies it unless it deletes something (#5)
- `bastion/waldur-keepalive/`, keeps the pipeline's Waldur token alive from the bastion
- `bastion/gitlab-runner/`, the deploy runner on the bastion and its account in the cluster (#19)
- `cluster/`, the cluster's own parts: namespaces, limits, the deploy accounts and the members' rights. A merge to main applies it (#20)
- `docs/access.md`, how a new member gets into the repos, the tenant and the cluster
- `scripts/sign-member.sh`, signs a member's certificate for the cluster
- `WORKLOG.md`, the work log
- The cluster add-ons and the five process documents, as the issues add them

Source: Fintraffic / digitraffic.fi, license CC 4.0 BY
