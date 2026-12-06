#!/bin/sh
# RabbitMQ's vhosts production and staging, each with its own user (issue #21), and that user's
# address in its namespace as the Secret rabbitmq, under RABBITMQ_URL. A service reads it with
# envFrom. The passwords come from the CI variables RABBITMQ_PRODUCTION_PASSWORD and
# RABBITMQ_STAGING_PASSWORD. They go through pipes and shell builtins, so they never show on a
# command line, and they never go into git.
#
# The job "cluster" in .gitlab-ci.yml runs this after RabbitMQ is up. Running it again changes
# nothing that is already right. A vhost without its password is left as it is.
set -eu

rmq() {
  kubectl -n data exec -i sts/rabbitmq-server -c rabbitmq -- "$@"
}

for env in production staging; do
  case $env in
    production) password=${RABBITMQ_PRODUCTION_PASSWORD:-} ;;
    staging) password=${RABBITMQ_STAGING_PASSWORD:-} ;;
  esac
  if [ -z "$password" ]; then
    echo "No password for $env, so its vhost, user and Secret stay as they are."
    continue
  fi

  # Quorum by default, so a queue declared without a type still keeps three copies.
  if ! rmq rabbitmqctl list_vhosts --silent | grep -qx "$env"; then
    rmq rabbitmqctl add_vhost "$env" --default-queue-type quorum
  fi

  if ! rmq rabbitmqctl list_users --silent | cut -f1 | grep -qx "$env"; then
    printf '%s' "$password" | rmq rabbitmqctl add_user "$env"
  elif ! printf '%s' "$password" | rmq rabbitmqctl authenticate_user "$env" > /dev/null 2>&1; then
    printf '%s' "$password" | rmq rabbitmqctl change_password "$env"
  fi
  rmq rabbitmqctl set_permissions --vhost "$env" "$env" '.*' '.*' '.*'

  encoded=$(printf '%s' "$password" | python3 -c '
import base64
import sys
from urllib.parse import quote

user = sys.argv[1]
password = quote(sys.stdin.read(), safe="")
url = f"amqp://{user}:{password}@rabbitmq.data.svc:5672/{user}"
print(base64.b64encode(url.encode()).decode())
' "$env")
  kubectl apply --server-side --force-conflicts --field-manager=gitlab-ci -f - <<EOF
apiVersion: v1
kind: Secret
metadata:
  name: rabbitmq
  namespace: $env
data:
  RABBITMQ_URL: $encoded
EOF
done
