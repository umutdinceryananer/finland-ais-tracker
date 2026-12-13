# On-call

Who gets an alert, where, and what to do first. This is one of the five process documents (p. 8), and part 5 of the demo. The table of all alerts is in [`bastion/monitoring/README.md`](../bastion/monitoring/README.md), The alerts. It is kept there only, so this page links to it.

**One machine down is not an emergency.** Any one machine can be hard-rebooted without losing a report. Look, write "I look", and do not restart things in a hurry.

## Where alerts arrive

In **#general** of the Discord server for the alerts. Ask Umut for an invitation if you cannot see it. A message reads `Firing: <alert> on <machine>`, and `Resolved: ...` when it is over. An alert that stays firing is repeated every 4 hours. The watcher on the bastion posts there too when it moves the app address.

## Who looks

- Whoever sees an alert first writes **"I look"** under it, and writes the cause and what they did when it is over.
- During the demo one named person watches the channel: **Umut**
- A critical alert (ReportsNotAccepted, AppAddressDown, ReportsNotSaved, AcceptedReportDropped, MachineDown, RabbitMQNodeMissing, PostgresInstanceDown) that nobody has answered in 10 minutes: ask in the team's group chat.

## The first three steps, for every alert

1. **Read the alert.** The title says what and where, the text says what to look at.
2. **Find its row** in the table of [`bastion/monitoring/README.md`](../bastion/monitoring/README.md), The alerts. The column "Look at" says where to start.
3. **Open Grafana and the logs.** Open a tunnel and keep it open (SSH to the bastion first, `docs/access.md`):
   ```
   ssh -N -L 3000:127.0.0.1:3000 -L 9090:192.168.42.154:9090 ubuntu@193.40.156.144
   ssh ubuntu@193.40.156.144 'sudo cat /etc/grafana/admin-password'; echo
   ```

   Then http://localhost:3000, user `admin`, the password from the second line, dashboard "Ship Tracker overview". Logs are under Explore, Loki, for example `{namespace="production", app="ingest"}`. Prometheus, with its alerts, is at http://localhost:9090. For `kubectl` you also need the cluster tunnel (`docs/access.md`, Cluster).

## The important alerts

- **ReportsNotAccepted.** Reports are refused: this is the alert for stopped writes. If AppAddressDown fires too, start there. Otherwise look at ingest: `kubectl -n production get pods -l app.kubernetes.io/name=ingest`, and its log in Loki, `{namespace="production", app="ingest"} |= "publish failed"`. That line means that RabbitMQ does not confirm, so check RabbitMQ next (`kubectl -n data get pods`).
- **ReportsNotSaved.** Reports are accepted but wait in the queue. Nothing is lost yet, they are safe in RabbitMQ. Look at tracker's pods and log (`{namespace="production", app="tracker"}`) and at PostgreSQL (`kubectl -n data get cluster pg`). When tracker or PostgreSQL is back, the queue empties by itself.
- **AcceptedReportDropped** (from the logs). tracker threw away a report that ingest had accepted, so that report is lost. The line `dropping invalid report` in tracker's log says what was wrong with it. Tell Umut.
- **AppAddressDown.** Users cannot reach the app. `ssh ubuntu@193.40.156.144 'sudo journalctl -u watcher -n 50'` shows which machine holds the address and whether the watcher moved it, which takes seconds. If it stays down, check `systemctl status watcher` on the bastion. If ReportsNotAccepted fires too, start here.
- **TraefikDown.** One machine's Traefik does not answer, and the watcher does not move the address onto it. `kubectl -n kube-system get pods -o wide | grep traefik`, then its log. If that machine holds the address, expect AppAddressDown.
- **MachineDown.** Silent for 2 minutes, so not a plain reboot (back in about 30 s). Check the machine in Waldur and by SSH through the bastion, and `kubectl get nodes`. After 5 minutes Kubernetes moves the pods, but PostgreSQL and RabbitMQ wait for their disk.
- **RabbitMQNodeMissing.** Fewer than 3 nodes. The queues still work with two. `kubectl -n data get pods` shows which is missing. It usually follows a MachineDown and resolves with it.
- **PostgresInstanceDown.** Fewer than 2 instances. Writes wait and the reports wait safely in RabbitMQ, so watch that ReportsNotSaved does not grow. `kubectl -n data get pods` and `kubectl -n data get cluster pg` show the primary and the standby.
- **BackupLate.** The last hourly dump is over 2 hours old. Nothing is lost yet. `ssh ubuntu@193.40.156.144 'sudo journalctl -u pg-backup -n 50'`, and `bastion/backup/README.md`. Check that `/srv/backups` is not full.
- **BastionServiceDown.** A service on the bastion is not running. `systemctl status <service>` on the bastion, where the name is in the alert. If it is `blackbox_exporter`, the alert only says that the check of the app address from outside is off. If it is `watcher`, nothing moves the address off a machine that fails, so start it first: `sudo systemctl start watcher`.

## When to ask for help, and whom

Ask when two machines are down, two RabbitMQ nodes or both PostgreSQL instances are missing, ReportsNotSaved or AcceptedReportDropped fires (a report may be lost), you cannot reach the bastion, the cause is not clear after 15 minutes, or you would have to delete or restart something you do not understand.

Ask **Umut**, who built the monitoring and the cluster, in the team's group chat or Discord. Write what you tried and what you saw, with a screenshot or the error text.

Afterwards add a line to `WORKLOG.md`, and if something here was missing or wrong, fix this document in a merge request.