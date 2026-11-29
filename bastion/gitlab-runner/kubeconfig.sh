#!/bin/sh
# Prints the deploy runner's kubeconfig (issue #19). Run it as root on a k3s machine, after
# cluster-access.yaml is applied. The README pipes its output straight into the runner's
# kubeconfig on the bastion, so the token is never shown. The address is k3s-1's.
set -eu

secret() {
  k3s kubectl -n kube-system get secret deploy-runner-token -o "jsonpath={.data.$1}"
}
ca=$(secret 'ca\.crt')
token=$(secret token | base64 -d)
if [ -z "$ca" ] || [ -z "$token" ]; then
  echo "The Secret kube-system/deploy-runner-token has no token yet. Apply cluster-access.yaml first." >&2
  exit 1
fi

cat <<EOF
apiVersion: v1
kind: Config
clusters:
  - name: rebased
    cluster:
      server: https://192.168.42.218:6443
      certificate-authority-data: $ca
contexts:
  - name: deploy-runner
    context:
      cluster: rebased
      user: deploy-runner
current-context: deploy-runner
users:
  - name: deploy-runner
    user:
      token: $token
EOF
