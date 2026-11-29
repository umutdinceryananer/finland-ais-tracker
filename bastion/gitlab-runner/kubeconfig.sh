#!/bin/sh
# Prints a kubeconfig for one of the deploy accounts (issues #19 and #20). Run it as root on a k3s
# machine, after cluster/ is applied:
#
#   sh kubeconfig.sh                     the runner's own account, kube-system/deploy-runner
#   sh kubeconfig.sh staging deploy      the account that deploys to staging
#   sh kubeconfig.sh production deploy   the account that deploys to production
#
# The README pipes the output straight into a file on the bastion, so the token is never shown.
# The address is k3s-1's.
set -eu

namespace=${1:-kube-system}
account=${2:-deploy-runner}

secret() {
  k3s kubectl -n "$namespace" get secret "$account-token" -o "jsonpath={.data.$1}"
}
ca=$(secret 'ca\.crt')
token=$(secret token | base64 -d)
if [ -z "$ca" ] || [ -z "$token" ]; then
  echo "The Secret $namespace/$account-token has no token yet. Apply cluster/ first." >&2
  exit 1
fi

# A deploy account starts in its own namespace. The runner's own account starts in default, so
# that a command without -n never lands in kube-system by mistake.
if [ $# -gt 0 ]; then
  context_namespace=$namespace
else
  context_namespace=default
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
  - name: $account@$namespace
    context:
      cluster: rebased
      user: $account@$namespace
      namespace: $context_namespace
current-context: $account@$namespace
users:
  - name: $account@$namespace
    user:
      token: $token
EOF
