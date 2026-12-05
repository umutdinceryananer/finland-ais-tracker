#!/bin/sh
# Keeps a report that RabbitMQ gives up on, instead of dropping it (issue #21).
#
# A quorum queue counts a delivery as failed when its consumer crashes or loses its connection
# before the ack, or rejects the message. After 20 failed deliveries it drops the message, unless
# the queue has a dead-letter exchange. Since RabbitMQ 4.3 a nack with requeue does not count, and
# that is what tracker sends while PostgreSQL is down. So it takes something like 20 crashes of
# tracker while it holds the same reports, and with a prefetch of 50 that is 50 reports at once.
#
# The policy ais-reports-dead-letter sends such a report to the exchange ais.reports.dead, which
# passes it on to the queue ais.reports.dead. There it stays until a member looks at it
# (docs/access.md). With the strategy at-least-once, a report leaves ais.reports only after
# ais.reports.dead has confirmed it. That strategy needs the overflow reject-publish, which
# changes nothing here, because ais.reports has no length limit. Only one policy applies to a
# queue, so any other setting for ais.reports belongs in this one.
#
# ingest and tracker declare ais.reports themselves, and the policy applies to it whenever it is
# declared. Both vhosts get the same. The job "cluster" in .gitlab-ci.yml runs this after
# rabbitmq_users.sh. Running it again changes nothing that is already right.
set -eu

# rabbitmqctl import_definitions does not see the end of its standard input through kubectl exec
# and waits for ever, so the definitions go into a file in the pod first. /tmp is read-only there.
import='f=/var/lib/rabbitmq/definitions-$$.json
cat > "$f" && rabbitmqctl import_definitions --timeout 60 "$f"
status=$?
rm -f "$f"
exit $status'

for env in production staging; do
  sed "s/@VHOST@/$env/g" <<'EOF' | kubectl -n data exec -i sts/rabbitmq-server -c rabbitmq -- sh -c "$import"
{
  "exchanges": [
    {"name": "ais.reports.dead", "vhost": "@VHOST@", "type": "fanout", "durable": true,
     "auto_delete": false, "internal": false, "arguments": {}}
  ],
  "queues": [
    {"name": "ais.reports.dead", "vhost": "@VHOST@", "durable": true, "auto_delete": false,
     "arguments": {"x-queue-type": "quorum"}}
  ],
  "bindings": [
    {"source": "ais.reports.dead", "vhost": "@VHOST@", "destination": "ais.reports.dead",
     "destination_type": "queue", "routing_key": "", "arguments": {}}
  ],
  "policies": [
    {"name": "ais-reports-dead-letter", "vhost": "@VHOST@", "pattern": "^ais\\.reports$",
     "apply-to": "quorum_queues", "priority": 1,
     "definition": {"dead-letter-exchange": "ais.reports.dead", "dead-letter-strategy": "at-least-once",
                    "overflow": "reject-publish", "delivery-limit": 20}}
  ]
}
EOF
done
