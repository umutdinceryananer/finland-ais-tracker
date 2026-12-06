#!/usr/bin/env python3
"""Moves the app address to a healthy machine when the machine that holds it stops answering (#18).

The app's floating IP sits on the own port of one k3s machine (docs/decisions.md, App address).
Four times a second this sends that machine's Traefik, on its internal address and port 8443, an
HTTPS request that Traefik answers itself, and once a second the other machines'. A machine is
healthy when its Traefik answers with any HTTP status. When the holder fails three checks in a
row, about 1 s, the watcher asks Waldur to put the floating IP on the port of a healthy machine
with attach_to_port, and waits until Waldur has moved it before it would move it again.

Every 10 minutes one API request keeps the Waldur token alive, because Waldur renews a token that
is used. When Waldur refuses the token, when the address moves, and when no machine is healthy,
the watcher posts to Discord through a webhook. It runs on the bastion as the systemd service
watcher (bastion/watcher/README.md). The token and the webhook come from systemd credentials and
are never printed.

Usage: watcher.py [--config FILE] [--dry-run] [--check-token] [--token-file FILE]
  --dry-run      checks and decides, but does not move the address or post to Discord
  --check-token  makes the token request once, posts the alert if Waldur refuses the token, and stops
  --token-file   reads the token from this file instead, by hand only; with a wrong token and
                 --check-token it tries the alert
"""

import argparse
import json
import os
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

CHECK_EVERY = 0.25  # seconds between checks of the holder
OTHERS_EVERY = 1.0  # seconds between checks of the other machines
CHECK_TIMEOUT = 0.3  # seconds one check may take; a healthy one takes a few milliseconds
FAILURES_BEFORE_MOVE = 3
MOVE_TIMEOUT = 60.0  # seconds to wait for Waldur to move the address
KEEPALIVE_EVERY = 600.0
REREAD_EVERY = 60.0  # seconds between reads of where the address is, in case someone moved it


def log(text: str) -> None:
    # The journal stamps each line itself; by hand the line gets its own time.
    stamp = "" if os.environ.get("INVOCATION_ID") else time.strftime("%H:%M:%S") + f".{int(time.time() * 1000) % 1000:03d}  "
    print(stamp + text, flush=True)


def secret(name: str, fallback: str) -> str:
    """A systemd credential, or the given file when run by hand as root."""
    folder = os.environ.get("CREDENTIALS_DIRECTORY")
    path = Path(folder) / name if folder else Path(fallback)
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""


class Waldur:
    def __init__(self, api: str, token: str):
        self.api = api
        self.token = token

    def call(self, method: str, url: str, body: dict | None = None) -> tuple[int | None, object]:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Token {self.token}", "Accept": "application/json", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                text = response.read().decode()
                return response.status, (json.loads(text) if text else {})
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode(errors="replace")[:200]
        except OSError as error:
            return None, str(error)


class Discord:
    """Posts alerts. An alert of the same kind waits 5 minutes, so a failure that repeats every few
    seconds does not flood the channel; the journal still gets every one."""

    QUIET = 300.0

    def __init__(self, webhook: str, dry_run: bool):
        self.webhook = webhook
        self.dry_run = dry_run
        self.last: dict[str, float] = {}

    def post(self, text: str, kind: str = "") -> None:
        log(f"alert: {text}")
        if kind:
            now = time.monotonic()
            if now - self.last.get(kind, -self.QUIET) < self.QUIET:
                return
            self.last[kind] = now
        if self.dry_run or not self.webhook:
            return
        request = urllib.request.Request(self.webhook, data=json.dumps({"content": f"[watcher] {text}"}).encode(),
                                         method="POST", headers={"Content-Type": "application/json",
                                                                 "User-Agent": "rebased-watcher"})
        try:
            urllib.request.urlopen(request, timeout=10).close()
        except OSError as error:
            log(f"Discord did not take the alert: {error.__class__.__name__}")


class Machine:
    def __init__(self, name: str, address: str, port_url: str):
        self.name = name
        self.address = address
        self.port_url = port_url
        self.failures = 0  # checks failed in a row
        self.successes = 0  # checks passed in a row
        self.checked_at = 0.0

    @property
    def healthy(self) -> bool:
        return self.successes >= 2


def traefik_answers(address: str, host: str, port: int, context: ssl.SSLContext) -> bool:
    """True when Traefik on this machine answers an HTTPS request with any status.

    The TLS name is host, so the machine must also serve the app's certificate. The request has no
    Host header, so Traefik's HTTP server answers it with 400 itself, before any router sees it.
    With a name that an Ingress serves, Traefik would pass the check on to the app's pods, and a
    pod on a machine that is down would fail the check of a healthy machine (3 December, #17).
    """
    try:
        with socket.create_connection((address, port), timeout=CHECK_TIMEOUT) as raw:
            raw.settimeout(CHECK_TIMEOUT)
            with context.wrap_socket(raw, server_hostname=host) as tls:
                tls.sendall(b"GET / HTTP/1.1\r\nConnection: close\r\n\r\n")
                with tls.makefile("rb") as response:
                    status_line = response.readline(128)
                return status_line.startswith(b"HTTP/1.") and status_line.endswith(b"\n")
    except (OSError, ssl.SSLError):
        return False


class Watcher:
    def __init__(self, config: dict, waldur: Waldur, discord: Discord, dry_run: bool):
        self.config = config
        self.waldur = waldur
        self.discord = discord
        self.dry_run = dry_run
        self.machines = [Machine(m["name"], m["address"], m["port_url"]) for m in config["machines"]]
        self.context = ssl.create_default_context()
        self.holder: Machine | None = None
        self.token_ok = True
        self.none_healthy_since: float | None = None

    def check(self, machine: Machine) -> bool:
        ok = traefik_answers(machine.address, self.config["host"], self.config["port"], self.context)
        machine.checked_at = time.monotonic()
        if ok:
            machine.successes += 1
            machine.failures = 0
        else:
            machine.failures += 1
            machine.successes = 0
        return ok

    def read_holder(self) -> None:
        status, fip = self.waldur.call("GET", self.config["floating_ip"])
        self.note_token(status)
        if status != 200 or not isinstance(fip, dict):
            log(f"cannot read the floating IP: {status}")
            return
        port = fip.get("port")
        holder = next((m for m in self.machines if m.port_url == port), None)
        if holder is not self.holder:
            log(f"the app address {fip.get('address')} is on {holder.name if holder else port or 'no port'}")
        self.holder = holder

    def note_token(self, status: int | None) -> None:
        if status in (401, 403) and self.token_ok:
            self.token_ok = False
            self.discord.post("Waldur refuses the token, so the watcher cannot move the app address. "
                              "A member must put in a new token (bastion/waldur-keepalive/README.md).")
        elif status is not None and status < 400 and not self.token_ok:
            self.token_ok = True
            self.discord.post("Waldur takes the token again.")

    def move(self, reason: str) -> None:
        candidates = [m for m in self.machines if m is not self.holder and m.healthy]
        if not candidates:
            if self.none_healthy_since is None:
                self.none_healthy_since = time.monotonic()
                self.discord.post(f"{reason}, and no other machine's Traefik answers, so the app address stays.")
            return
        self.none_healthy_since = None
        target = max(candidates, key=lambda m: m.successes)
        source = self.holder.name if self.holder else "no machine"
        log(f"{reason}: moving the app address from {source} to {target.name}")
        if self.dry_run:
            self.holder = target
            return
        started = time.monotonic()
        status, answer = self.waldur.call("POST", self.config["floating_ip"] + "attach_to_port/", {"port": target.port_url})
        self.note_token(status)
        if status not in (200, 201, 202):
            self.discord.post(f"{reason}, and Waldur refused to move the app address to {target.name}: {status}",
                              kind="move refused")
            time.sleep(5)
            return
        while time.monotonic() - started < MOVE_TIMEOUT:
            time.sleep(0.5)
            status, fip = self.waldur.call("GET", self.config["floating_ip"])
            if status == 200 and isinstance(fip, dict) and fip.get("port") == target.port_url and fip.get("state") == "OK":
                break
        took = time.monotonic() - started
        self.read_holder()
        if self.holder is target:
            self.discord.post(f"{reason}: moved the app address from {source} to {target.name} in {took:.1f} s.")
        else:
            self.discord.post(f"{reason}: asked Waldur to move the app address to {target.name}, "
                              f"but after {took:.0f} s it is still on {self.holder.name if self.holder else 'no machine'}.")

    def run(self) -> None:
        log(f"watching {', '.join(f'{m.name} ({m.address})' for m in self.machines)} for {self.config['host']}:"
            f"{self.config['port']}{', dry run' if self.dry_run else ''}")
        for machine in self.machines:
            self.check(machine)
            self.check(machine)
        self.read_holder()
        if self.holder is None or not self.holder.healthy:
            self.move("at the start the app address is not on a machine whose Traefik answers")
        last_keepalive = last_reread = time.monotonic()
        while True:
            started = time.monotonic()
            if self.holder is not None:
                if not self.check(self.holder) and self.holder.failures == 1:
                    log(f"{self.holder.name} did not answer")
                if self.holder.failures >= FAILURES_BEFORE_MOVE:
                    self.move(f"{self.holder.name} stopped answering")
                elif self.holder.successes == 1:
                    log(f"{self.holder.name} answers again")
            else:
                self.move("the app address is on no machine")
            for machine in self.machines:
                if machine is not self.holder and started - machine.checked_at >= OTHERS_EVERY:
                    self.check(machine)
            if started - last_reread >= REREAD_EVERY:
                self.read_holder()
                last_reread = started
            if started - last_keepalive >= KEEPALIVE_EVERY:
                status, _ = self.waldur.call("GET", self.config["api"] + "users/me/")
                self.note_token(status)
                if status != 200:
                    log(f"token keepalive: {status}")
                last_keepalive = started
            time.sleep(max(0.0, CHECK_EVERY - (time.monotonic() - started)))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", default=str(Path(__file__).with_name("config.json")))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--check-token", action="store_true")
    parser.add_argument("--token-file")
    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    if args.token_file:
        token = Path(args.token_file).read_text(encoding="utf-8").strip()
    else:
        token = secret("waldur-token", "/etc/waldur/token")
    if not token:
        sys.exit("No Waldur token: /etc/waldur/token is missing or empty.")
    webhook = secret("discord-webhook", "/etc/watcher/discord-webhook")
    if not webhook:
        log("No Discord webhook in /etc/watcher/discord-webhook, so alerts go only to the journal.")
    watcher = Watcher(config, Waldur(config["api"], token), Discord(webhook, args.dry_run), args.dry_run)
    if args.check_token:
        status, _ = watcher.waldur.call("GET", config["api"] + "users/me/")
        log(f"Waldur answered the token request with {status}")
        watcher.note_token(status)
        sys.exit(0 if status == 200 else 1)
    watcher.run()


if __name__ == "__main__":
    main()
