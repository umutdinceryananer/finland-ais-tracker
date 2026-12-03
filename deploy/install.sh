#!/bin/sh
# Installs this commit of the load generator on the bastion (infra #28). The job "install" in
# .gitlab-ci.yml runs it from main on the deploy runner, as the user gitlab-runner, in a checkout
# of the repo. deploy/setup-bastion.sh must have run once before.
#
# Each commit gets its own folder in /opt/loadgen/releases with its own virtual environment.
# /opt/loadgen/current points at the new one only when it is complete, so a failed install leaves
# the last one in use. The three newest releases are kept, so going back is changing the link.
set -eu

commit=${CI_COMMIT_SHA:?the commit to install}
releases=/opt/loadgen/releases
release=$releases/$commit

rm -rf "$release"
mkdir -p "$release"
cp -r loadgen requirements.txt "$release/"
python3 -m venv "$release/venv"
"$release/venv/bin/pip" install --quiet --disable-pip-version-check -r "$release/requirements.txt"
# -P: import the release itself, not the checkout this runs in.
PYTHONPATH="$release" "$release/venv/bin/python" -P -m loadgen --help > /dev/null

ln -sfn "$release" /opt/loadgen/current.new
mv -T /opt/loadgen/current.new /opt/loadgen/current
ls -1dt "$releases"/* | tail -n +4 | xargs -r rm -rf

echo "Installed $commit. Run it on the bastion with: loadgen --help"
