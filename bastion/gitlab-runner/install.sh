#!/bin/sh
# Installs GitLab Runner and kubectl on the bastion (issue #19). Run it as root. It can run again,
# for example after a version below was changed.
#
# Both are single files at a fixed version. The script checks each download against the SHA-256
# written here and stops if it differs, so a changed download never runs. GitLab Runner stays on
# the major.minor of gitlab.cs.taltech.ee and kubectl on the version of k3s, as both projects
# recommend. The README says where the SHA-256 values come from.
set -eu

RUNNER_VERSION=v19.5.4 # gitlab.cs.taltech.ee runs GitLab 19.5
RUNNER_SHA256=d5967b20369d11c22981cf866afc388dc40d237acb17c9607db4b465b54e4702
KUBECTL_VERSION=v1.37.2 # k3s on the three machines is v1.37.2+k3s1
KUBECTL_SHA256=c04487523e7aa7d1493f7808174c899db93d7a9cf57531420cd76b9bd415f8f4

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# has_sha256 FILE SHA256: true when FILE exists and has that SHA-256.
has_sha256() {
  [ -f "$1" ] && echo "$2  $1" | sha256sum --check --status
}

# put URL SHA256 DEST: puts the file from URL at DEST, unless DEST already is that file.
put() {
  if has_sha256 "$3" "$2"; then
    echo "$3 is already the right version"
    return
  fi
  curl --fail --silent --show-error --location --proto '=https' --output "$tmp/download" "$1"
  if ! has_sha256 "$tmp/download" "$2"; then
    echo "The download from $1 does not have the expected SHA-256. Nothing was installed." >&2
    exit 1
  fi
  # A running runner keeps the old file open; stop it while the file is replaced.
  if [ "$3" = /usr/local/bin/gitlab-runner ]; then
    systemctl stop gitlab-runner 2>/dev/null || true
  fi
  install -m 755 "$tmp/download" "$3"
  echo "Installed $3"
}

download_verified() {
  url=$1
  expected_sha256=$2
  destination=$3

  curl --fail --silent --show-error --location \
    --proto '=https' --output "$destination" "$url"

  if ! has_sha256 "$destination" "$expected_sha256"; then
    echo "The download from $url does not have the expected SHA-256. Nothing was installed." >&2
    return 1
  fi
}

download_verified \
  "https://gitlab-runner-downloads.s3.amazonaws.com/$RUNNER_VERSION/binaries/gitlab-runner-linux-amd64" \
  "$RUNNER_SHA256" "$tmp/gitlab-runner"

download_verified \
  "https://dl.k8s.io/release/$KUBECTL_VERSION/bin/linux/amd64/kubectl" \
  "$KUBECTL_SHA256" "$tmp/kubectl"

# Both checks have passed — you can now proceed with the installation.
systemctl stop gitlab-runner 2>/dev/null || true
install -m 755 "$tmp/gitlab-runner" /usr/local/bin/gitlab-runner
install -m 755 "$tmp/kubectl" /usr/local/bin/kubectl

# The jobs run as this user, never as root.
if ! id gitlab-runner >/dev/null 2>&1; then
  useradd --comment 'GitLab Runner' --create-home --shell /bin/bash gitlab-runner
  # Ubuntu's default dotfiles can make every job fail. The GitLab Runner docs say to remove them.
  rm -f /home/gitlab-runner/.bash_logout /home/gitlab-runner/.bashrc /home/gitlab-runner/.profile
  echo "Created the user gitlab-runner"
fi

# A systemd service, so the runner starts again after a reboot.
if [ ! -f /etc/systemd/system/gitlab-runner.service ]; then
  gitlab-runner install --user=gitlab-runner --working-directory=/home/gitlab-runner
fi
systemctl enable --quiet gitlab-runner
systemctl start gitlab-runner

echo
gitlab-runner --version | head -n 1
kubectl version --client | head -n 1
echo "Service: $(systemctl is-active gitlab-runner), at boot: $(systemctl is-enabled gitlab-runner)"
