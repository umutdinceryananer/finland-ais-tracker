"""Replays the recording to ingest at a stated rate (infra issue #12).

Every report that ingest accepts with a 2xx goes into `accepted.tsv` as soon as the answer
arrives, so the list survives a crash of the load generator. A report without a 2xx answer is sent
again with the same body, so with the same key, until ingest accepts it. Only an answer that says
the report itself is wrong, a 4xx other than 408 and 429, ends the retries. The report then goes
into `rejected.tsv`.
"""

import argparse
import asyncio
import itertools
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable

import httpx

from loadgen import recording
from loadgen.recording import Report


@dataclass
class Stats:
    sent: int = 0  # reports sent at least once
    accepted: int = 0
    rejected: int = 0
    retries: int = 0  # attempts after the first one
    in_flight: int = 0
    next_due: float = 0.0  # event loop time when the next report is due
    paused_seconds: float = 0.0  # time the replay waited for ingest and did not catch up on


KEY_COLUMNS = "mmsi\ttime\tlat\tlon"


def key_columns(report: Report) -> str:
    """The report's key as it was sent, one column each, so a test can compare it with the database."""
    return "\t".join(str(value) for value in report.key)


class Log:
    """The accepted.tsv and rejected.tsv of one run."""

    def __init__(self, folder: str):
        os.makedirs(folder, exist_ok=True)
        self.folder = folder
        self._accepted = open(os.path.join(folder, "accepted.tsv"), "x", encoding="utf-8")
        self._accepted.write(f"{KEY_COLUMNS}\tnumber\tattempts\taccepted_at_ms\n")
        self._rejected = open(os.path.join(folder, "rejected.tsv"), "x", encoding="utf-8")
        self._rejected.write(f"{KEY_COLUMNS}\tnumber\tstatus\tanswer\n")
        self.sync()

    def accepted(self, report: Report, attempts: int) -> None:
        self._accepted.write(f"{key_columns(report)}\t{report.number}\t{attempts}\t{time.time_ns() // 1_000_000}\n")
        self._accepted.flush()

    def rejected(self, report: Report, status: int, answer: str) -> None:
        answer = " ".join(answer.split())[:200]
        self._rejected.write(f"{key_columns(report)}\t{report.number}\t{status}\t{answer}\n")
        self._rejected.flush()

    def sync(self) -> None:
        """Pushes the lists to the disk, so they also survive a hard reboot of this machine."""
        for f in (self._accepted, self._rejected):
            f.flush()
            os.fsync(f.fileno())

    def close(self) -> None:
        self.sync()
        self._accepted.close()
        self._rejected.close()


def is_permanent(status: int) -> bool:
    """True when sending the same report again cannot help."""
    return 400 <= status < 500 and status not in (408, 429)


async def send(
    client: httpx.AsyncClient,
    report: Report,
    log: Log,
    stats: Stats,
    first_backoff: float = 0.5,
    max_backoff: float = 10.0,
) -> None:
    backoff = first_backoff
    attempts = 0
    while True:
        attempts += 1
        if attempts > 1:
            stats.retries += 1
        try:
            answer = await client.post("/v1/reports", json=report.body)
        except httpx.HTTPError:
            pass  # no answer, for example while the app address moves: send it again
        else:
            if answer.is_success:
                log.accepted(report, attempts)
                stats.accepted += 1
                return
            if is_permanent(answer.status_code):
                log.rejected(report, answer.status_code, answer.text)
                stats.rejected += 1
                return
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, max_backoff)


async def replay(
    reports: Iterable[Report],
    client: httpx.AsyncClient,
    log: Log,
    stats: Stats,
    rate: float,
    max_in_flight: int = 200,
    stop_at: float | None = None,
    first_backoff: float = 0.5,
) -> None:
    """Starts one report every 1/rate seconds and waits until all of them are accepted or rejected.

    When ingest is slow or down, at most max_in_flight reports wait for an answer and the rest wait
    to be sent. Afterwards the replay goes on at the stated rate instead of catching up in a burst.
    """
    loop = asyncio.get_running_loop()
    slots = asyncio.Semaphore(max_in_flight)
    tasks: set[asyncio.Task] = set()

    def done(task: asyncio.Task) -> None:
        tasks.discard(task)
        stats.in_flight -= 1
        slots.release()

    interval = 1 / rate
    stats.next_due = loop.time()
    for report in reports:
        if stop_at is not None and loop.time() >= stop_at:
            break
        wait = stats.next_due - loop.time()
        if wait > 0:
            await asyncio.sleep(wait)
        await slots.acquire()
        late = loop.time() - stats.next_due
        if late > 1:
            stats.paused_seconds += late
            stats.next_due = loop.time()
        stats.next_due += interval
        stats.sent += 1
        stats.in_flight += 1
        task = asyncio.create_task(send(client, report, log, stats, first_backoff))
        tasks.add(task)
        task.add_done_callback(done)
    if tasks:
        await asyncio.gather(*tasks)


async def print_progress(stats: Stats, log: Log, every: float = 10.0) -> None:
    loop = asyncio.get_running_loop()
    start = time.monotonic()
    last_accepted = 0
    while True:
        await asyncio.sleep(every)
        log.sync()
        minutes, seconds = divmod(int(time.monotonic() - start), 60)
        per_second = (stats.accepted - last_accepted) / every
        last_accepted = stats.accepted
        behind = max(0.0, loop.time() - stats.next_due)
        print(
            f"{minutes:4d}:{seconds:02d}  sent {stats.sent}  accepted {stats.accepted} ({per_second:.1f}/s)  "
            f"retries {stats.retries}  rejected {stats.rejected}  waiting {stats.in_flight}  "
            f"behind {behind:.1f} s  paused {stats.paused_seconds:.0f} s",
            flush=True,
        )


async def run(args: argparse.Namespace, log: Log, stats: Stats) -> None:
    shift = 0 if args.original_time else int(time.time()) - recording.first_time(args.recording)
    reports: Iterable[Report] = recording.read(args.recording, shift)
    if args.limit is not None:
        reports = itertools.islice(reports, args.limit)

    limits = httpx.Limits(max_connections=args.max_in_flight, max_keepalive_connections=args.max_in_flight)
    async with httpx.AsyncClient(base_url=args.url, timeout=args.timeout, limits=limits) as client:
        health = await client.get("/healthz")
        if not health.is_success:
            raise SystemExit(f"{args.url}/healthz answered {health.status_code}, not starting")

        print(f"Run {log.folder}: {args.rate:g} reports per second to {args.url}, times moved by {shift} s", flush=True)
        stop_at = None
        if args.minutes is not None:
            stop_at = asyncio.get_running_loop().time() + args.minutes * 60
        progress = asyncio.create_task(print_progress(stats, log))
        try:
            await replay(reports, client, log, stats, args.rate, args.max_in_flight, stop_at)
        finally:
            progress.cancel()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m loadgen", description=__doc__.split("\n")[0])
    parser.add_argument("recording", help="the folder with the ais-*.tsv.gz parts")
    parser.add_argument("--url", default="http://localhost:8000", help="where ingest answers (default: %(default)s)")
    parser.add_argument("--rate", type=float, default=50, help="reports per second (default: %(default)s)")
    parser.add_argument("--minutes", type=float, help="stop sending new reports after this many minutes")
    parser.add_argument("--limit", type=int, help="send at most this many reports")
    parser.add_argument(
        "--original-time",
        action="store_true",
        help="send the recorded times; by default the recording is moved so that it starts now",
    )
    parser.add_argument("--out", default="runs", help="folder for the run's lists (default: %(default)s)")
    parser.add_argument(
        "--max-in-flight", type=int, default=200, help="reports that may wait for an answer at once (default: %(default)s)"
    )
    parser.add_argument("--timeout", type=float, default=10, help="seconds to wait for one answer (default: %(default)s)")
    args = parser.parse_args(argv)

    folder = os.path.normpath(os.path.join(args.out, datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")))
    log = Log(folder)
    stats = Stats()
    try:
        asyncio.run(run(args, log, stats))
    except KeyboardInterrupt:
        print("Stopped. Reports that were still waiting for an answer are not in accepted.tsv.", flush=True)
    finally:
        log.close()
        print(
            f"Sent {stats.sent}, accepted {stats.accepted}, rejected {stats.rejected}, retries {stats.retries}, "
            f"paused {stats.paused_seconds:.0f} s. Lists in {folder}",
            flush=True,
        )
