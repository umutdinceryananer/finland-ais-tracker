#!/bin/sh
# PostgreSQL's passwords and the services' addresses (issue #22). For each environment it makes
#
#   - in data, the Secrets pg-tracker-<environment> and pg-watch-<environment>, which CloudNativePG
#     sets as the roles' passwords (cluster/postgres/roles.yaml)
#   - in the environment's namespace, the Secrets postgres-tracker and postgres-watch with
#     DATABASE_URL, which the services read with envFrom. tracker writes through pg-rw, the
#     primary. watch reads through pg-r, which answers while either instance is away
#
# and lets each role connect only to its own environment's database. The passwords come from the
# CI variables POSTGRES_TRACKER_PRODUCTION_PASSWORD, POSTGRES_WATCH_PRODUCTION_PASSWORD,
# POSTGRES_TRACKER_STAGING_PASSWORD and POSTGRES_WATCH_STAGING_PASSWORD. They go through pipes and
# shell builtins, so they never show on a command line, and they never go into git.
#
# The job "cluster" in .gitlab-ci.yml runs this after PostgreSQL is up. Running it again changes
# nothing that is already right. An environment without both passwords is left as it is.
set -eu

b64() {
  base64 | tr -d '\n'
}

for env in production staging; do
  case $env in
    production)
      tracker=${POSTGRES_TRACKER_PRODUCTION_PASSWORD:-}
      watch=${POSTGRES_WATCH_PRODUCTION_PASSWORD:-} ;;
    staging)
      tracker=${POSTGRES_TRACKER_STAGING_PASSWORD:-}
      watch=${POSTGRES_WATCH_STAGING_PASSWORD:-} ;;
  esac
  if [ -z "$tracker" ] || [ -z "$watch" ]; then
    echo "No passwords for $env, so its roles, Secrets and database stay as they are."
    continue
  fi

  for service in tracker watch; do
    role="${service}_$env"
    if [ "$service" = tracker ]; then password=$tracker; host=pg-rw; else password=$watch; host=pg-r; fi
    username=$(printf '%s' "$role" | b64)
    encoded=$(printf '%s' "$password" | b64)
    url=$(printf '%s' "$password" | python3 -c '
import base64
import sys
from urllib.parse import quote

password = quote(sys.stdin.read(), safe="")
role, host, env = sys.argv[1:]
user = quote(role, safe="")
database = quote(env, safe="")
url = f"postgresql://{user}:{password}@{host}.data.svc:5432/{database}?sslmode=require"
print(base64.b64encode(url.encode()).decode())
' "$role" "$host" "$env")
    kubectl apply --server-side --force-conflicts --field-manager=gitlab-ci -f - <<EOF
apiVersion: v1
kind: Secret
metadata:
  name: pg-$service-$env
  namespace: data
  labels:
    cnpg.io/reload: "true"
type: kubernetes.io/basic-auth
data:
  username: $username
  password: $encoded
---
apiVersion: v1
kind: Secret
metadata:
  name: postgres-$service
  namespace: $env
data:
  DATABASE_URL: $url
EOF
  done

  # The roles and the database exist once CloudNativePG has the passwords. Then only the
  # environment's own roles may connect to its database; the owner tracker may anyway.
  kubectl -n data wait --for=jsonpath='{.status.applied}'=true \
    "databaserole/tracker-$env" "databaserole/watch-$env" "database/$env" --timeout=300s
  primary=$(kubectl -n data get cluster pg -o jsonpath='{.status.currentPrimary}')
  kubectl -n data exec -i "$primary" -c postgres -- psql -v ON_ERROR_STOP=1 -X -q <<EOF
REVOKE CONNECT ON DATABASE $env FROM PUBLIC;
GRANT CONNECT ON DATABASE $env TO watch_$env;
EOF
  echo "$env: roles tracker_$env and watch_$env, database $env, Secrets postgres-tracker and postgres-watch."
done

# The backup's role (#30, cluster/postgres/backup.yaml): its password from the CI variable
# POSTGRES_BACKUP_PASSWORD into the Secret pg-backup, and a connection to both databases. The same
# password is on the bastion in /etc/pg-backup/password (bastion/backup/README.md).
backup=${POSTGRES_BACKUP_PASSWORD:-}
if [ -z "$backup" ]; then
  echo "No POSTGRES_BACKUP_PASSWORD, so the role backup stays as it is."
  exit 0
fi
kubectl apply --server-side --force-conflicts --field-manager=gitlab-ci -f - <<EOF
apiVersion: v1
kind: Secret
metadata:
  name: pg-backup
  namespace: data
  labels:
    cnpg.io/reload: "true"
type: kubernetes.io/basic-auth
data:
  username: $(printf '%s' backup | b64)
  password: $(printf '%s' "$backup" | b64)
EOF
kubectl -n data wait --for=jsonpath='{.status.applied}'=true \
  databaserole/backup database/production database/staging --timeout=300s
primary=$(kubectl -n data get cluster pg -o jsonpath='{.status.currentPrimary}')
kubectl -n data exec -i "$primary" -c postgres -- psql -v ON_ERROR_STOP=1 -X -q <<EOF
GRANT CONNECT ON DATABASE production TO backup;
GRANT CONNECT ON DATABASE staging TO backup;
EOF
echo "backup: role backup, Secret pg-backup, may connect to production and staging."
