#!/bin/sh
# What the bastion needs once before the pipeline can install the load generator (infra #28).
# Run it as root on the bastion; running it again changes nothing:
#
#   ssh ubuntu@193.40.156.144 'sudo sh -s' < deploy/setup-bastion.sh
#
# - python3.12-venv, so that a release gets its own virtual environment
# - /opt/loadgen, where the deploy runner (user gitlab-runner) puts each release
# - /srv/loadgen, where members keep the recording and the runs' lists, as the user ubuntu
# - /usr/local/bin/loadgen, which runs the current release from any folder
# - the user live-bridge, /etc/live-bridge and the service live-bridge@, for "loadgen live"
set -eu

if ! python3 -c 'import ensurepip' 2>/dev/null; then
  apt-get update -q
  DEBIAN_FRONTEND=noninteractive apt-get install -y -q python3.12-venv
fi

install -d -o gitlab-runner -g gitlab-runner -m 755 /opt/loadgen /opt/loadgen/releases
install -d -o ubuntu -g ubuntu -m 755 /srv/loadgen /srv/loadgen/recording /srv/loadgen/runs

cat > /usr/local/bin/loadgen <<'EOF'
#!/bin/sh
# The load generator's current release, which its pipeline installed (infra #28). -P keeps a
# loadgen folder in the current directory from being run instead.
exec env PYTHONPATH=/opt/loadgen/current /opt/loadgen/current/venv/bin/python -P -m loadgen "$@"
EOF
chmod 755 /usr/local/bin/loadgen

# The live bridge, "loadgen live", as a service per namespace (README, The live feed). This does
# not start a bridge: that is "systemctl enable --now live-bridge@production" (or @staging).
id live-bridge >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin live-bridge
install -d -m 755 /etc/live-bridge
echo 'URL=https://staging.ships.yananer.dev:8443' > /etc/live-bridge/staging.env
echo 'URL=https://ships.yananer.dev:8443' > /etc/live-bridge/production.env
cat > /etc/systemd/system/live-bridge@.service <<'EOF'
[Unit]
# One bridge per namespace: live-bridge@staging and live-bridge@production.
# /etc/live-bridge/<namespace>.env says where its ingest answers.
Description=The live Digitraffic AIS feed to ingest in %i (loadgen live)
Documentation=https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-loadgen/-/blob/main/README.md
Wants=network-online.target
After=network-online.target

[Service]
User=live-bridge
# The group of node_exporter's textfile folder, which pg-backup set up for its own metrics (infra
# bastion/backup/setup.sh). The bridge writes its file there, for the alert LiveFeedStopped.
SupplementaryGroups=pgbackup
EnvironmentFile=/etc/live-bridge/%i.env
ExecStart=/usr/local/bin/loadgen live --url ${URL} --name %i --metrics /var/lib/node_exporter/textfile/live_bridge_%i.prom
# A crash, or ingest that does not answer at the start, ends the process: start it again.
Restart=always
RestartSec=30
ProtectSystem=strict
ReadWritePaths=/var/lib/node_exporter/textfile
ProtectHome=true
PrivateTmp=true
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
echo "The bastion is ready for the load generator."
