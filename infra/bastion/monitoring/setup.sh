#!/bin/sh
# Installs or updates the monitoring on the bastion (issue #31): Prometheus, Alertmanager, Loki,
# Grafana, node_exporter and blackbox_exporter, each a systemd service with its own user. Run it as
# root from a copy of this folder; README.md has the commands. Running it again installs only the
# versions that changed, puts the configuration in place after checking it, and keeps the data,
# Grafana's password and the Discord webhook.
set -eu

PROMETHEUS=3.16.0
ALERTMANAGER=0.35.1
NODE_EXPORTER=1.13.1
BLACKBOX_EXPORTER=0.29.1
LOKI=3.7.11
GRAFANA=13.3.2
NODE_EXPORTER_FULL=46 # revision of grafana.com dashboard 1860

here=$(cd "$(dirname "$0")" && pwd)
versions=/usr/local/lib/monitoring
install -d -m 755 "$versions"

apt_install() {
  # The first backup setup ran into unattended-upgrades, which holds apt's lock for a while.
  apt-get -o DPkg::Lock::Timeout=600 update -q
  DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 install -y -q "$@"
}

# A Prometheus project's release from GitHub, checked against its sha256sums.txt.
release() { # <repo> <name> <version> <binaries...>
  repo=$1 name=$2 version=$3
  shift 3
  [ "$(cat "$versions/$name" 2>/dev/null)" = "$version" ] && return 0
  tmp=$(mktemp -d)
  file=$name-$version.linux-amd64.tar.gz
  curl -fsSL -o "$tmp/$file" "https://github.com/$repo/releases/download/v$version/$file"
  curl -fsSL -o "$tmp/sums" "https://github.com/$repo/releases/download/v$version/sha256sums.txt"
  (cd "$tmp" && grep "  $file\$" sums | sha256sum -c --quiet)
  tar -xzf "$tmp/$file" -C "$tmp"
  for bin in "$@"; do install -m 755 "$tmp/$name-$version.linux-amd64/$bin" /usr/local/bin/; done
  rm -rf "$tmp"
  echo "$version" > "$versions/$name"
  echo "installed $name $version"
}

release prometheus/prometheus prometheus "$PROMETHEUS" prometheus promtool
release prometheus/alertmanager alertmanager "$ALERTMANAGER" alertmanager amtool
release prometheus/node_exporter node_exporter "$NODE_EXPORTER" node_exporter
release prometheus/blackbox_exporter blackbox_exporter "$BLACKBOX_EXPORTER" blackbox_exporter

if [ "$(cat "$versions/loki" 2>/dev/null)" != "$LOKI" ]; then
  command -v unzip > /dev/null || apt_install unzip
  tmp=$(mktemp -d)
  curl -fsSL -o "$tmp/loki-linux-amd64.zip" "https://github.com/grafana/loki/releases/download/v$LOKI/loki-linux-amd64.zip"
  curl -fsSL -o "$tmp/sums" "https://github.com/grafana/loki/releases/download/v$LOKI/SHA256SUMS"
  (cd "$tmp" && grep -E '[ *]loki-linux-amd64[.]zip$' sums | sed 's/[ *]*loki-linux/  loki-linux/' | sha256sum -c --quiet)
  unzip -q "$tmp/loki-linux-amd64.zip" -d "$tmp"
  install -m 755 "$tmp/loki-linux-amd64" /usr/local/bin/loki
  rm -rf "$tmp"
  echo "$LOKI" > "$versions/loki"
  echo "installed loki $LOKI"
fi

if [ "$(dpkg-query -W -f='${Version}' grafana 2>/dev/null)" != "$GRAFANA" ]; then
  install -d -m 755 /etc/apt/keyrings
  curl -fsSL https://apt.grafana.com/gpg.key | gpg --dearmor --yes -o /etc/apt/keyrings/grafana.gpg
  echo "deb [signed-by=/etc/apt/keyrings/grafana.gpg] https://apt.grafana.com stable main" > /etc/apt/sources.list.d/grafana.list
  apt-mark unhold grafana > /dev/null 2>&1 || true
  apt_install "grafana=$GRAFANA"
  apt-mark hold grafana > /dev/null
  echo "installed grafana $GRAFANA"
fi

for user in prometheus alertmanager loki node_exporter blackbox; do
  id "$user" > /dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin "$user"
done
install -d -o prometheus -g prometheus -m 750 /var/lib/prometheus
install -d -o alertmanager -g alertmanager -m 750 /var/lib/alertmanager
install -d -o loki -g loki -m 750 /var/lib/loki
# Other services report here for node_exporter's textfile collector; pg-backup writes its last
# success (bastion/backup/pg-backup.sh).
install -d -m 755 /var/lib/node_exporter
if getent group pgbackup > /dev/null; then
  install -d -g pgbackup -m 2775 /var/lib/node_exporter/textfile
else
  install -d -m 755 /var/lib/node_exporter/textfile
fi

# The configuration goes in only after its own tool has checked it.
install -d -m 755 /etc/prometheus /etc/alertmanager /etc/loki /etc/blackbox_exporter
promtool check config --syntax-only "$here/prometheus.yml" > /dev/null
promtool check rules "$here/alerts.yml" > /dev/null
install -m 644 "$here/prometheus.yml" "$here/alerts.yml" /etc/prometheus/
[ -e /etc/alertmanager/discord-webhook ] || install -m 640 -g alertmanager /dev/null /etc/alertmanager/discord-webhook
amtool check-config "$here/alertmanager.yml" > /dev/null
install -m 644 "$here/alertmanager.yml" /etc/alertmanager/
loki -config.file="$here/loki.yml" -verify-config > /dev/null 2>&1
install -m 644 "$here/loki.yml" /etc/loki/
install -d -m 755 /etc/loki/rules /etc/loki/rules/fake
install -m 644 "$here/loki-alerts.yml" /etc/loki/rules/fake/alerts.yml
blackbox_exporter --config.file="$here/blackbox.yml" --config.check > /dev/null 2>&1
install -m 644 "$here/blackbox.yml" /etc/blackbox_exporter/

# Grafana: its password once, the data sources, and the dashboards.
if ! [ -s /etc/grafana/admin-password ]; then
  (umask 027 && openssl rand -base64 24 | tr -d '\n' > /etc/grafana/admin-password)
  chgrp grafana /etc/grafana/admin-password
fi
install -m 644 "$here/grafana/datasources.yaml" /etc/grafana/provisioning/datasources/rebased.yaml
install -m 644 "$here/grafana/dashboards.yaml" /etc/grafana/provisioning/dashboards/rebased.yaml
install -d -m 755 /var/lib/grafana/dashboards/rebased
install -m 644 "$here"/grafana/dashboards/*.json /var/lib/grafana/dashboards/rebased/
full=/var/lib/grafana/dashboards/rebased/node-exporter-full.json
if [ "$(cat "$versions/node-exporter-full" 2>/dev/null)" != "$NODE_EXPORTER_FULL" ]; then
  curl -fsSL -o "$full" "https://grafana.com/api/dashboards/1860/revisions/$NODE_EXPORTER_FULL/download"
  echo "$NODE_EXPORTER_FULL" > "$versions/node-exporter-full"
fi

install -m 644 "$here"/systemd/*.service /etc/systemd/system/
install -d -m 755 /etc/systemd/system/grafana-server.service.d
install -m 644 "$here/systemd/grafana-server.conf" /etc/systemd/system/grafana-server.service.d/rebased.conf
systemctl daemon-reload
for unit in prometheus alertmanager loki node_exporter blackbox_exporter grafana-server; do
  systemctl enable --quiet "$unit"
  systemctl restart "$unit"
done
sleep 5

# Grafana 13 makes its admin with the password admin although GF_SECURITY_ADMIN_PASSWORD__FILE is
# set (4 December), so the password from the file is set here on every run. Trying the old password
# first would count as a failed login, and after five of them Grafana locks the admin for five
# minutes. The CLI runs from Grafana's folder, because it stops when its user may not read the
# current one, and it needs the server's data folder, or it changes a database of its own.
for _ in $(seq 30); do curl -fs -o /dev/null http://127.0.0.1:3000/api/health && break; sleep 2; done
(cd /usr/share/grafana && runuser -u grafana -- grafana cli --homepath /usr/share/grafana --config /etc/grafana/grafana.ini \
  --configOverrides cfg:default.paths.data=/var/lib/grafana \
  admin reset-admin-password --password-from-stdin < /etc/grafana/admin-password > /dev/null 2>&1)

for unit in prometheus alertmanager loki node_exporter blackbox_exporter grafana-server; do
  echo "$unit: $(systemctl is-active "$unit")"
done
