# monitoring

Metrics, logs, dashboards and alerts for the Ship Tracker (#31). They run on the bastion, outside the cluster, so they keep working while a k3s machine is down. The cluster only runs the agents that feed them (`cluster/monitoring.yaml`).

| Where | What | Does |
|---|---|---|
| bastion | Prometheus 3.16 | Keeps the metrics 15 days. Scrapes node_exporter on all four machines itself, so a machine that stops answering shows within 15 s, and takes what Alloy pushes from the cluster |
| bastion | blackbox_exporter 0.29 | Every 15 s it asks `https://ships.yananer.dev:8443` the way a user does, sends a test report the way a ship does, and asks each machine's Traefik the way the watcher does |
| bastion | Alertmanager 0.35 | Sends every alert of `alerts.yml` to the team's Discord channel, and again when it is resolved |
| bastion | Loki 3.7 | Keeps the pods' logs 7 days, and checks them for the alert in `loki-alerts.yml` |
| bastion | Grafana 13.3 | The dashboards: "Ship Tracker overview", one each for ingest, tracker and watch, and "Node Exporter Full" from grafana.com |
| bastion | node_exporter 1.13 | The bastion itself, its services (an alert when the watcher stops), and pg-backup's last success |
| every k3s machine | node_exporter | The machine, on the host network, port 9100 |
| every k3s machine | Grafana Alloy 1.22 | Sends the metrics and logs of the pods on its machine to the bastion |
| one k3s machine | kube-state-metrics 2.20 | What Kubernetes thinks of its objects: pods, restarts, machines |

Nothing here has an address outside the tenant. Grafana and Alertmanager listen only on the bastion's localhost, Prometheus and Loki on its internal address 192.168.42.154, where the cluster pushes to them. From outside, the bastion takes only SSH.

A service's metrics are scraped when its container port is named `metrics`. Its logs reach Loki anyway, with the labels `namespace`, `pod`, `container`, `app` and `machine`.

## Grafana

With SSH to the bastion, open a tunnel and keep it open while you look:

```
ssh -N -L 3000:127.0.0.1:3000 -L 9090:192.168.42.154:9090 ubuntu@193.40.156.144
```

Then http://localhost:3000, user `admin`. The password is made on the bastion when Grafana is installed; this prints it in your terminal:

```
ssh ubuntu@193.40.156.144 'sudo cat /etc/grafana/admin-password'; echo
```

Prometheus itself, with its targets and alerts, is at http://localhost:9090 through the same tunnel. Logs are in Grafana under Explore, Loki, for example `{namespace="data", app="rabbitmq"}`.

## Discord

The alerts go to #general of a Discord server of their own. The team talks in a group DM, and a group DM cannot have a webhook. Ask Umut for an invitation to see them.

Alertmanager posts to the webhook in `/etc/alertmanager/discord-webhook`. The URL lets anyone post to the channel, so it goes only into that file. This reads it from the clipboard on Windows and does not print it:

```
powershell -NoProfile -Command Get-Clipboard |
  ssh ubuntu@193.40.156.144 "sudo sh -c 'umask 027 && cat > /etc/alertmanager/discord-webhook && chgrp alertmanager /etc/alertmanager/discord-webhook' && sudo systemctl restart alertmanager"
```

The watcher has its own copy in `/etc/watcher/discord-webhook` (`bastion/watcher/README.md`); the same URL may go into both.

## The SLO

**99.9 % of the test reports are accepted within 1 second, over 7 days.**

The bastion sends a test report to production every 15 s (`prometheus.yml`, job `report`). It goes the whole way of a ship's report: the app address, Traefik, ingest and RabbitMQ. Only a 202 within a second counts. So the SLO is measured at every hour of the day, also when no load generator runs. The 0.1 % that may fail is 10 minutes in 7 days. A hard reboot of one machine uses up to one of them.

The first row of "Ship Tracker overview" shows the share of the last 7 days and how much of the 0.1 % is left.

The test report is always the same one, so tracker saves it once. On the map it is the buoy 992769999 in front of Tallinn. Staging gets its own test reports, for the alert only.

## The alerts

| Alert | Fires when | Look at |
|---|---|---|
| ReportsNotAccepted | 5 of the last 16 test reports got no 202 within a second. That is a minute after reports stop | ingest's pods and their log. `publish failed` means that RabbitMQ does not confirm. If AppAddressDown fires too, start there |
| ReportsNotSaved | More than 100 reports have waited in the queue for 5 minutes | tracker's pods and their log, and PostgreSQL. The reports are safe in RabbitMQ meanwhile |
| AcceptedReportDropped, from the logs | tracker wrote "dropping invalid report" in the last 5 minutes | That line in tracker's log. ingest checks every report, so it should never happen, and the report is lost |
| AppAddressDown | The app address has not answered the bastion for 1 minute | Which machine holds the address (`journalctl -u watcher` on the bastion) and whether its Traefik answers |
| TraefikDown | One machine's Traefik has not answered for 2 minutes | That machine's Traefik pod. The watcher does not move the address there meanwhile |
| MachineDown | A machine's node_exporter has not answered for 2 minutes | The machine. One that was hard-rebooted is back after about 30 s, so this does not fire for a reboot |
| KubernetesMachineNotReady | Kubernetes has called a machine not ready for 2 minutes | After 5 minutes Kubernetes moves its pods; PostgreSQL and RabbitMQ wait for their disk |
| DiskFilling | A disk is over 90% full for 10 minutes | On a k3s machine etcd, RabbitMQ and PostgreSQL share it; on the bastion `/srv/backups` holds the dumps |
| MemoryLow | A machine has less than 10% of its memory free for 10 minutes | The biggest pods, in the overview's memory panel |
| PodRestarting | A container restarted more than twice in 15 minutes | Its logs in Loki |
| PodNotRunning | A pod has been Pending, Failed or Unknown for 10 minutes | `kubectl describe pod` |
| RabbitMQNodeMissing | Fewer than 3 RabbitMQ nodes have reported for 3 minutes | The queues still work with two |
| PostgresInstanceDown | Fewer than 2 PostgreSQL instances have answered for 3 minutes | Writes wait meanwhile, and the reports wait in RabbitMQ |
| BackupLate, BackupNeverRan | The last hourly dump is over 2 hours old, or never reported | `journalctl -u pg-backup` on the bastion (`bastion/backup/README.md`) |
| BastionServiceDown, BastionServiceFailed | A service on the bastion is not running for 2 minutes, or failed | `systemctl status <service>` on the bastion |
| LiveFeedStopped | No live report has been accepted for 5 minutes, in staging or production, also when the bridge crashed | `journalctl -u live-bridge@<namespace>` on the bastion. "NOT connected" points at Digitraffic, "given up" or retries at ingest (loadgen README, The live feed) |

## Install and update

From the `infra` directory, on a network that may SSH to the bastion. The script downloads the pinned versions and checks them against their checksums, checks every configuration with its own tool before it puts it in place, and restarts the services. Running it again changes only what changed and keeps the data, Grafana's password and the webhook:

```
tar -czf - -C bastion monitoring | ssh ubuntu@193.40.156.144 'rm -rf /tmp/monitoring && tar -xzf - -C /tmp && sudo sh /tmp/monitoring/setup.sh; rm -rf /tmp/monitoring'
```

The cluster's part is in `cluster/monitoring.yaml` and comes with the rest of `cluster/`.

## Check

```
ssh ubuntu@193.40.156.144 'systemctl is-active prometheus alertmanager loki grafana-server node_exporter blackbox_exporter'
```

In Prometheus, Status, Target health lists what it scrapes, and the query `count by (job) (up)` counts what Alloy pushes.
