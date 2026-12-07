# Cost report

What the Ship Tracker costs, what we asked for against what we use, and the right size. The prices are from ETAIS. The use is measured by our own Prometheus from 4 to 7 December 2026, with the load tests at 50 and 100 reports a second and the hard reboots in it.

## What it costs

ETAIS bills the tenant's quota, not what runs in it.

| | Quota | Price a month | Cost a month |
|---|---:|---:|---:|
| CPU | 8 cores | €1.44 per core | €11.52 |
| Memory | 16 GB | €0.72 per GB | €11.52 |
| Disk | 160 GB | €0.0216 per GB | €3.46 |
| **Together** | | | **€26.50** |

**So far it cost €52.99, or €65.71 with VAT.** ETAIS billed November and December in full, although the tenant was made on 28 November. The two public addresses cost nothing.

## What we asked for, and why

| Part | Size | Why |
|---|---|---|
| k3s-1, k3s-2, k3s-3 | 2 cores, 4 GB and a 40 GB disk each | Kubernetes and RabbitMQ go on only while most of their members are there. With three, any one machine can go down. With two, none could |
| Bastion | 2 cores, 4 GB, 20 GB disk | The only way in with SSH. It also runs what must not go down with the cluster: the monitoring, the hourly backups and the watcher. And the deploy runner and the load generator |
| Backup volume | 20 GB | A disk of its own, so that the backups outlive the bastion |
| Public address 193.40.156.41 | | The app, HTTPS on port 8443. The watcher moves it to a machine that answers |
| Public address 193.40.156.144 | | SSH to the bastion. It has to work when the app's machines do not |

## Asked for against used

| | Asked for | Used on average | Used at most |
|---|---:|---:|---:|
| CPU of a k3s machine | 2 cores | 0.4 | 1.5 |
| Memory of a k3s machine | 3.8 GiB | 1.6 GiB | 2.1 GiB |
| Disk of a k3s machine | 40 GB | | 8 GB |
| CPU of the bastion | 2 cores | 0.2 | 0.8 |
| Memory of the bastion | 3.8 GiB | 0.9 GiB | 1.1 GiB |
| Disk of the bastion | 20 GB | | 7 GB |
| Backup volume | 20 GB | | 1 GB |

A 4 GB machine shows 3.8 GiB to its system. The CPU at most is the highest average over 5 minutes.

In the cluster, a pod of ingest, tracker or watch asks for 96 MiB and used 29 to 42 MiB. PostgreSQL asks for 512 MiB and used 150. RabbitMQ asks for 640 MiB and used 206. These two get more on purpose: the database is still small, and when PostgreSQL is away the reports pile up in RabbitMQ.

## The right size

At the load we state, 50 reports a second, a week is 30 million reports. With its index a report takes 168 bytes in the database, so a week takes about 5 GB, and one backup of it about 0.6 GB.

| Part | Now | Right size | Why |
|---|---|---|---|
| k3s machines | 2 cores, 4 GB | the same | TalTech's next smaller size has 1 core and 2 GB. A machine uses up to 1.5 cores and 2.1 GiB, and when one stays down, the other two also take over its pods |
| Their disks | 3 × 40 GB | 3 × 20 GB | 8 GB are used now, and about 13 GB with a week of reports |
| Bastion | 2 cores, 4 GB | 1 core, 2 GB | It uses 1.1 GiB at most, and outside of our tests no load generator runs on it |
| Backup volume | 20 GB | 40 GB | We keep 48 hourly and 7 daily backups. With a week of reports in each they take about 35 GB |
| **Quota** | 8 cores, 16 GB, 160 GB | 7 cores, 14 GB, 120 GB | |
| **Cost a month** | **€26.50** | **€22.75** | **€3.75 less, 14 %** |

We did not change it before the demo. Every team gets the same quota, and smaller disks would mean making all three k3s machines again.
