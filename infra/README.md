# iti8801-rebased-infra

The project home of the Ship Tracker. Terraform, the cluster setup, the work log and the process documents live here, and so do the milestones and issues for all five repos.

The Ship Tracker is the ITI8801 Cloud Architectures and DevOps team project of team rebased, Nikolai Kester, Anastassija Rõžko, Barış Can Ünal and Umut Dinçer Yananer.

## The idea

Large ships carry a radio that keeps sending their ID, position and speed. This system is called AIS. Coast stations pick up these messages, and Finland publishes them for free through [Digitraffic](https://digitraffic.fi/en/marine-traffic).

The Ship Tracker takes in these position reports, saves each one once and shows every ship on a live map of the Baltic Sea. The reports come from the live feed, through `loadgen live`, and from a recording, which the load generator replays at a stated rate. Marks for ships that go silent or move slowly inside a watch area are planned but not built yet.

The app itself stays small. The course points come from keeping it running under load, through deploys, and while its machines are hard-rebooted.

## Architecture

![Ship Tracker architecture](docs/architecture.svg)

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

The full list, with the reasons and the sources, is in [docs/decisions.md](docs/decisions.md).

## How we work

Milestones and issues for all five repos live in the [infra repo](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra/-/milestones). Pick an issue, and add a line to the work log for every piece of work.

## How to work with it

Everything here reaches the tenant through a pipeline on main, and a merge request shows what it would change first.

- **Terraform**, `terraform/`: a merge request runs `terraform plan` and shows the counts on its page, with the full plan in the job log. A merge to main applies it, but stops when the plan would delete or replace something; then a member reads the plan and starts the job `apply-with-deletions`. To plan on a laptop, put the Waldur and k3s tokens into `terraform/waldur.auto.tfvars` and `terraform/k3s.auto.tfvars`, which git ignores, and run `terraform init` and `terraform plan` in `terraform/`.
- **The cluster**, `cluster/`: a merge to main runs the job `cluster` on the deploy runner. It prints a diff, applies `cluster/` and then the folders that need CRDs from it, and sets up the users of RabbitMQ and PostgreSQL. By hand, through the tunnel in `docs/access.md`, the commands are the ones in that job.
- **Checks**: `terraform fmt -check` and `terraform validate` in `terraform/`, `kubectl kustomize cluster/` for the manifests, and the plan on the merge request. The failure tests are in `poc/`, each with how it ran and what it showed, and their results are in `docs/decisions.md`.
- **The services** deploy themselves with `ci/service.yml`. `ci/README.md` says how a service uses it, and `docs/deploy.md` how to deploy to production and roll back.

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
- `bastion/watcher/`, moves the app address to a healthy machine when the one that holds it stops answering (#18)
- `bastion/monitoring/`, Prometheus, Loki, Grafana and Alertmanager with the dashboards, the alerts and the SLO (#31, #36)
- `bastion/backup/`, the hourly dumps of PostgreSQL (#30)
- `cluster/`, the cluster's own parts: namespaces, limits, the deploy accounts and the members' rights (#20), Traefik on 8443 and cert-manager with the app's certificate (#17), RabbitMQ (#21) and PostgreSQL (#22). A merge to main applies it
- `scripts/rabbitmq_users.sh` and `scripts/postgres_users.sh`, the vhosts, roles and passwords of RabbitMQ and PostgreSQL, and the Secrets that give the services their addresses
- `scripts/rabbitmq_dead_letter.sh`, the queue for reports that RabbitMQ gives up on, so that none is dropped (#21)
- `ci/`, the shared build and deploy that every service's pipeline includes, with an example service (#23)
- `poc/rabbitmq-reboot-test/`, the test that hard-rebooted a machine while RabbitMQ took messages (#21)
- `docs/access.md`, `docs/deploy.md`, `docs/developer-path.md`, `docs/on-call.md` and `docs/restore.md`, the five process documents: how a member gets in, how a service is deployed and rolled back, how a developer works, who answers an alert, and how a database is put back from a dump
- `docs/post-mortem.md`: why ingest refused reports for three minutes on 6 December, and what we changed
- `docs/cost.md`: what the tenant costs, what we use of it, and the right size
- `docs/FRONTEND.md`: what watch's map page reads from the API and how often, for whoever changes the page
- `scripts/sign-member.sh`, signs a member's certificate for the cluster
- `WORKLOG.md`, the work log

Source: Fintraffic / digitraffic.fi, license CC 4.0 BY
