#!/usr/bin/env python3
"""Moves the app's floating IP to another machine when the app address stops answering (issue #2, plan B).

Prototype of the watcher that will run on the bastion. Twice a second it opens a TCP connection to
the check address. After three failures in a row it asks Waldur to put the floating IP on the next
port in the list, with attach_to_port, and then waits until the address answers again before it
would move it once more, so it does not flap while Waldur is still working. Every ten minutes it
makes one API request, which keeps the Waldur token alive (Waldur renews a token that is used).

Usage:
    python fip_watcher.py <floating IP url> <port url> <port url> [--check HOST:PORT] [--minutes N]

The check address defaults to the floating IP's address, port 22. This prototype cannot see
whether the next machine is healthy; the bastion version should check each machine's own
address first and pick a healthy one.

The Waldur token comes from WALDUR_TOKEN, else terraform/waldur.auto.tfvars. It is never printed.
"""

import argparse
import json
import os
import re
import socket
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

TFVARS = Path(__file__).resolve().parents[2] / "terraform" / "waldur.auto.tfvars"
INTERVAL = 0.5
FAILURES_BEFORE_MOVE = 3
KEEPALIVE_SECONDS = 600


def log(text):
    print(f"{datetime.now().strftime('%H:%M:%S.%f')[:-3]}  {text}", flush=True)


def waldur_token():
    if os.environ.get("WALDUR_TOKEN"):
        return os.environ["WALDUR_TOKEN"]
    return re.search(r'waldur_token\s*=\s*"([^"]+)"', TFVARS.read_text(encoding="utf-8")).group(1)


def call(method, url, token, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Token {token}", "Accept": "application/json", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            text = response.read().decode()
            return response.status, (json.loads(text) if text else {})
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode(errors="replace")[:300]
    except OSError as error:
        return None, str(error)


def answers(host, port):
    try:
        socket.create_connection((host, port), timeout=1).close()
        return True
    except OSError:
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("floating_ip_url")
    parser.add_argument("port_urls", nargs="+")
    parser.add_argument("--check", help="HOST:PORT to watch, default <floating IP>:22")
    parser.add_argument("--minutes", type=float, default=10.0)
    args = parser.parse_args()

    token = waldur_token()
    api = args.floating_ip_url.split("/api/")[0] + "/api/"
    status, fip = call("GET", args.floating_ip_url, token)
    if status != 200:
        raise SystemExit(f"Cannot read the floating IP: {status} {fip}")
    host, port = (args.check.rsplit(":", 1) if args.check else (fip["address"], "22"))
    port = int(port)
    log(f"watching {host}:{port}, floating IP {fip['address']} is on {fip.get('port')}")

    end = time.time() + args.minutes * 60
    failures = 0
    moved_at = None
    last_keepalive = time.time()
    while time.time() < end:
        started = time.time()
        ok = answers(host, port)
        if ok:
            if moved_at is not None:
                log(f"answers again, {time.time() - moved_at:.1f} s after the move was asked")
                moved_at = None
            failures = 0
        else:
            failures += 1
            if failures == 1:
                log("no answer")
            if failures == FAILURES_BEFORE_MOVE and moved_at is None:
                status, fip = call("GET", args.floating_ip_url, token)
                current = fip.get("port") if status == 200 else None
                others = [p for p in args.port_urls if p != current]
                target = others[0]
                log(f"{failures} failures in a row, moving the floating IP to {target}")
                status, answer = call("POST", args.floating_ip_url + "attach_to_port/", token, {"port": target})
                moved_at = time.time()
                log(f"attach_to_port answered {status} {answer if status not in (200, 202) else ''}")
        if time.time() - last_keepalive > KEEPALIVE_SECONDS:
            status, _ = call("GET", api + "users/me/", token)
            log(f"token keepalive: {status}")
            last_keepalive = time.time()
        time.sleep(max(0.0, INTERVAL - (time.time() - started)))
    log("finished")


if __name__ == "__main__":
    main()
