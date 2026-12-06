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
from typing import Callable, Iterable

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
    unreadable: int = 0  # places in the recording that could not be read and were skipped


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


class SetupError(Exception):
    """ingest's address or login is wrong, so no report can get through."""


def classify(status: int) -> str:
    """What to do with a report after this answer: "accepted", "rejected", "retry" or "setup".

    "setup" is every answer that is about the address or the login and not about the report, like a
    redirect, 401 or 404.
    """
    if 200 <= status < 300:
        return "accepted"
    if status in (400, 413, 422):  # the report itself is wrong
        return "rejected"
    if status in (408, 425, 429) or status >= 500:
        return "retry"
    return "setup"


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
            verdict = classify(answer.status_code)
            if verdict == "accepted":
                log.accepted(report, attempts)
                stats.accepted += 1
                return
            if verdict == "rejected":
                log.rejected(report, answer.status_code, answer.text)
                stats.rejected += 1
                return
            if verdict == "setup" and stats.accepted == 0:
                # Nothing got through yet, so the address or the login is wrong. Once ingest has
                # accepted a report, the address is right, and a report is sent again after such an
                # answer too: a Traefik that just started, for example after its machine was
                # hard-rebooted, answers 404 until it knows the Ingresses.
                raise SetupError(f"{answer.request.url} answered {answer.status_code}: is the address or the login wrong?")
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
    An error while sending, a SetupError or a list that cannot be written, stops the replay at once
    and is raised.
    """
    loop = asyncio.get_running_loop()
    slots = asyncio.Semaphore(max_in_flight)
    tasks: set[asyncio.Task] = set()
    errors: list[BaseException] = []

    def done(task: asyncio.Task) -> None:
        tasks.discard(task)
        stats.in_flight -= 1
        slots.release()
        if not task.cancelled() and task.exception() is not None:
            errors.append(task.exception())

    interval = 1 / rate
    stats.next_due = loop.time()
    for report in reports:
        if errors or (stop_at is not None and loop.time() >= stop_at):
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
    if tasks and not errors:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
    if errors:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise errors[0]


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

    def skip(where: str) -> None:
        stats.unreadable += 1
        if stats.unreadable <= 10:
            print(f"Skipped {where}: it cannot be read", flush=True)

    reports: Iterable[Report] = recording.read(args.recording, shift, skip)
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


def positive(kind: type) -> Callable[[str], float]:
    """For an option that must be more than 0: --rate 0 would divide by zero, and --max-in-flight 0
    would wait forever."""

    def parse(text: str) -> float:
        value = kind(text)
        if not value > 0:  # also catches nan
            raise argparse.ArgumentTypeError("must be more than 0")
        return value

    parse.__name__ = kind.__name__  # what argparse calls a value it cannot read
    return parse


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m loadgen", description=__doc__.split("\n")[0])
    parser.add_argument("recording", help="the folder with the ais-*.tsv.gz parts")
    parser.add_argument("--url", default="http://localhost:8000", help="where ingest answers (default: %(default)s)")
    parser.add_argument("--rate", type=positive(float), default=50, help="reports per second (default: %(default)s)")
    parser.add_argument("--minutes", type=positive(float), help="stop sending new reports after this many minutes")
    parser.add_argument("--limit", type=positive(int), help="send at most this many reports")
    parser.add_argument(
        "--original-time",
        action="store_true",
        help="send the recorded times; by default the recording is moved so that it starts now",
    )
    parser.add_argument("--out", default="runs", help="folder for the run's lists (default: %(default)s)")
    parser.add_argument(
        "--max-in-flight", type=positive(int), default=200, help="reports that may wait for an answer at once (default: %(default)s)"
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
    except SetupError as error:
        parser.exit(2, f"Stopped: {error}\n")
    finally:
        log.close()
        print(
            f"Sent {stats.sent}, accepted {stats.accepted}, rejected {stats.rejected}, retries {stats.retries}, "
            f"paused {stats.paused_seconds:.0f} s. Lists in {folder}",
            flush=True,
        )
