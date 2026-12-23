#!/usr/bin/env python3
"""Measures how long the app address stops answering while a machine goes down (issue #2).

Asks http://<address>/ ten times a second. The test page names the machine that answered,
so the output shows when the VIP moves and how long nothing answered in between. A gap is
counted from the last answer before it to the first answer after it.

Usage:
    python measure_gap.py <address> --minutes 5
    python measure_gap.py <address> --tcp 22    # when port 80 is blocked on the way

With --tcp it only checks that the port accepts connections, so it cannot name the machine.

Stop it early with Ctrl+C. It prints every gap again at the end.
"""

import argparse
import socket
import time
import urllib.request
from datetime import datetime


def ask(url, timeout):
    """Returns the name of the machine that answered, or None."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.read().decode().strip() or "?"
    except Exception:
        return None


def ask_tcp(host, port, timeout):
    """Returns a label if the port accepts a connection, or None."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return f"port {port}"
    except OSError:
        return None


def stamp(moment):
    return datetime.fromtimestamp(moment).strftime("%H:%M:%S.%f")[:-3]


def main():
    parser = argparse.ArgumentParser(description="Measures gaps in the answers of the app address")
    parser.add_argument("address", help="the app's floating IP")
    parser.add_argument("--minutes", type=float, default=5.0, help="how long to measure")
    parser.add_argument("--interval", type=float, default=0.1, help="seconds between requests")
    parser.add_argument("--timeout", type=float, default=0.5, help="seconds to wait for an answer")
    parser.add_argument("--tcp", type=int, metavar="PORT", help="check this TCP port instead of the web page")
    args = parser.parse_args()

    url = f"tcp://{args.address}:{args.tcp}" if args.tcp else f"http://{args.address}/"
    end = time.time() + args.minutes * 60
    current = "nobody yet"
    last_answer = None
    gap_started = None
    gaps = []

    print(f"Asking {url} every {args.interval} s for {args.minutes} minutes. Ctrl+C stops.", flush=True)
    try:
        while time.time() < end:
            asked = time.time()
            who = ask_tcp(args.address, args.tcp, args.timeout) if args.tcp else ask(url, args.timeout)
            if who != current:
                if who is None:
                    gap_started = last_answer if last_answer is not None else asked
                    print(f"{stamp(asked)}  no answer", flush=True)
                elif gap_started is not None:
                    gap = asked - gap_started
                    gaps.append((gap_started, asked, gap, who))
                    print(f"{stamp(asked)}  {who} answers, after {gap:.1f} s without an answer", flush=True)
                    gap_started = None
                else:
                    print(f"{stamp(asked)}  {who} answers", flush=True)
                current = who
            if who is not None:
                last_answer = asked
            time.sleep(max(0.0, args.interval - (time.time() - asked)))
    except KeyboardInterrupt:
        pass

    print("\nGaps:" if gaps else "\nNo gaps.")
    for started, ended, gap, who in gaps:
        print(f"  {stamp(started)} to {stamp(ended)}  {gap:.1f} s, then {who}")


if __name__ == "__main__":
    main()
