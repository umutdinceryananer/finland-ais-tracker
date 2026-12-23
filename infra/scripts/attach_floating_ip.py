#!/usr/bin/env python3
"""Puts a floating IP on a port with one Waldur API call, attach_to_port.

The Waldur Terraform provider cannot do this, see terraform/network.tf. The app's floating IP
sits on the own port of one machine, and this moves it to another machine's port. The watcher
on the bastion does the same when a machine stops answering, see poc/vip-test/fip_watcher.py.

Usage:
    python scripts/attach_floating_ip.py <floating IP url> <port url>

The floating IP url is the Terraform output app_floating_ip_url. A machine's port url is in
Waldur, under the machine's ports.

The Waldur token comes from the WALDUR_TOKEN environment variable, else from
terraform/waldur.auto.tfvars, else from TF_VAR_waldur_token. It is never printed.
"""

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

TFVARS = Path(__file__).resolve().parent.parent / "terraform" / "waldur.auto.tfvars"
WAIT_SECONDS = 120


def waldur_token():
    if os.environ.get("WALDUR_TOKEN"):
        return os.environ["WALDUR_TOKEN"]
    if TFVARS.exists():
        found = re.search(r'waldur_token\s*=\s*"([^"]+)"', TFVARS.read_text(encoding="utf-8"))
        if found:
            return found.group(1)
    if os.environ.get("TF_VAR_waldur_token"):
        return os.environ["TF_VAR_waldur_token"]
    sys.exit("No Waldur token: set WALDUR_TOKEN or fill in terraform/waldur.auto.tfvars")


def call(method, url, token, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Token {token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    })
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            text = response.read().decode()
            return json.loads(text) if text else {}
    except urllib.error.HTTPError as error:
        sys.exit(f"{method} {url} failed: HTTP {error.code} {error.read().decode()[:500]}")


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    floating_ip_url, port_url = sys.argv[1], sys.argv[2]
    token = waldur_token()

    floating_ip = call("GET", floating_ip_url, token)
    if floating_ip.get("port") == port_url:
        print(f"{floating_ip['address']} is already on that port")
        return

    call("POST", floating_ip_url + "attach_to_port/", token, {"port": port_url})
    print(f"Asked Waldur to put {floating_ip['address']} on the port, waiting")

    deadline = time.time() + WAIT_SECONDS
    while time.time() < deadline:
        time.sleep(3)
        floating_ip = call("GET", floating_ip_url, token)
        if floating_ip.get("port") == port_url and floating_ip.get("state") == "OK":
            print(f"Done: {floating_ip['address']} is on the port, runtime state {floating_ip.get('runtime_state')}")
            return
    sys.exit(f"Not done after {WAIT_SECONDS} s: state {floating_ip.get('state')}, port {floating_ip.get('port')}")


if __name__ == "__main__":
    main()
