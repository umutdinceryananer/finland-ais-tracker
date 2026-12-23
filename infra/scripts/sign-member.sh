#!/bin/sh
# Signs a member's certificate request for the cluster and prints the certificate (issue #20).
# docs/access.md says how to use it. Run it as root on a k3s machine:
#
#   sh sign-member.sh <GitLab username> <the request, base64 in one line>
#
# The request holds only the member's public key. Their private key never leaves their laptop.
# The cluster's own signer makes the certificate, valid until the tenant ends on 31 December
# 2026. The certificate alone gives no rights; cluster/members.yaml does.
set -eu

user=$1
request=$2
ends=2026-12-31T23:59:59Z
seconds=$(( $(date -u -d "$ends" +%s) - $(date -u +%s) ))
name=member-$user

# A request of the same name from an earlier try would block this one.
k3s kubectl delete csr "$name" --ignore-not-found >&2
k3s kubectl create -f - >&2 <<EOF
apiVersion: certificates.k8s.io/v1
kind: CertificateSigningRequest
metadata:
  name: $name
spec:
  request: $request
  signerName: kubernetes.io/kube-apiserver-client
  expirationSeconds: $seconds
  usages:
    - client auth
EOF

# Check that the request is for this user before approving it.
subject=$(k3s kubectl get csr "$name" -o jsonpath='{.spec.request}' | base64 -d |
  openssl req -noout -subject -nameopt RFC2253)
if [ "$subject" != "subject=CN=$user" ]; then
  echo "The request is for \"$subject\", not for CN=$user. Nothing was signed." >&2
  k3s kubectl delete csr "$name" >&2
  exit 1
fi
k3s kubectl certificate approve "$name" >&2

certificate=""
for _ in 1 2 3 4 5 6 7 8 9 10; do
  certificate=$(k3s kubectl get csr "$name" -o jsonpath='{.status.certificate}')
  [ -n "$certificate" ] && break
  sleep 1
done
if [ -z "$certificate" ]; then
  echo "The cluster did not sign the request within 10 seconds." >&2
  exit 1
fi
echo "$certificate" | base64 -d
