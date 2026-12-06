#!/bin/sh
# Installs this commit of the load generator on the bastion (infra #28). The job "install" in
# .gitlab-ci.yml runs it from main on the deploy runner, as the user gitlab-runner, in a checkout
# of the repo. deploy/setup-bastion.sh must have run once before.
#
# Each install builds its own folder in /opt/loadgen/releases, named after the commit and the job,
# with its own virtual environment. /opt/loadgen/current points at the new one only when it is
# complete. A failed install removes its own folder and leaves the last one in use. A retried job
# builds a new folder too, instead of replacing the one in use, which a running load test may still
# read. The three newest releases are kept, so going back is changing the link.
set -eu

commit=${CI_COMMIT_SHA:?the commit to install}
releases=/opt/loadgen/releases
release=$releases/$commit-${CI_JOB_ID:?the job that installs it}

mkdir "$release"
# Until the link points at it, a failed step removes the half-built release.
trap 'rm -rf "$release"' EXIT
cp -r loadgen requirements.txt "$release/"
python3 -m venv "$release/venv"
"$release/venv/bin/pip" install --quiet --disable-pip-version-check -r "$release/requirements.txt"
# -P: import the release itself, not the checkout this runs in.
PYTHONPATH="$release" "$release/venv/bin/python" -P -m loadgen --help > /dev/null

ln -sfn "$release" /opt/loadgen/current.new
mv -T /opt/loadgen/current.new /opt/loadgen/current
trap - EXIT
ls -1dt "$releases"/* | tail -n +4 | xargs -r rm -rf

echo "Installed $commit as $release. Run it on the bastion with: loadgen --help"
