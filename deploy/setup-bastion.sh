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
echo "The bastion is ready for the load generator."
