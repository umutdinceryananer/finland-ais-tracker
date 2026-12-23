"""Replays the recording to ingest at a stated rate (infra issue #12), and reads from watch (#27).

Every report that ingest accepts with a 2xx goes into `accepted.tsv` as soon as the answer
arrives, so the list survives a crash of the load generator. A report without a 2xx answer is sent
again with the same body, so with the same key, until ingest accepts it. Only an answer that says
the report itself is wrong, 400, 413 or 422, ends the retries, and the report goes into
`rejected.tsv`. An answer about the address or the login, like 404, stops a run in which ingest has
accepted nothing yet. Next to the writes, `reads.py` sends reads to watch at their own rate.
"""

import argparse
import asyncio
import itertools
import os
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Iterable

import httpx

from loadgen import recording
from loadgen.reads import ReadStats, RecentShips, latency_ms, read_loop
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
    ships: RecentShips | None = None,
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
        if ships is not None:
            ships.add(report.body["mmsi"])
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


async def print_progress(stats: Stats, log: Log, reads: ReadStats | None = None, every: float = 10.0) -> None:
    """Prints the writes every 10 seconds, and under them the reads of those 10 seconds."""
    loop = asyncio.get_running_loop()
    start = time.monotonic()
    last_accepted = 0
    last_sent = last_ok = last_errors = last_skipped = 0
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
        if reads is not None:
            window = reads.latencies[last_ok:]
            print(
                f"       reads {reads.sent - last_sent} ({(reads.sent - last_sent) / every:.1f}/s)  "
                f"ok {reads.ok - last_ok}  errors {reads.errors - last_errors}  "
                f"skipped {reads.skipped - last_skipped}  {latency_ms(window)}",
                flush=True,
            )
            last_sent, last_ok, last_errors, last_skipped = reads.sent, reads.ok, reads.errors, reads.skipped


async def run(args: argparse.Namespace, log: Log, stats: Stats, reads: ReadStats) -> None:
    shift = 0 if args.original_time else int(time.time()) - recording.first_time(args.recording)

    def skip(where: str) -> None:
        stats.unreadable += 1
        if stats.unreadable <= 10:
            print(f"Skipped {where}: it cannot be read", flush=True)

    reports: Iterable[Report] = recording.read(args.recording, shift, skip)
    if args.limit is not None:
        reports = itertools.islice(reports, args.limit)

    limits = httpx.Limits(max_connections=args.max_in_flight, max_keepalive_connections=args.max_in_flight)
    read_limits = httpx.Limits(max_connections=args.max_reads_in_flight, max_keepalive_connections=args.max_reads_in_flight)
    async with (
        httpx.AsyncClient(base_url=args.url, timeout=args.timeout, limits=limits) as client,
        httpx.AsyncClient(base_url=args.read_url or args.url, timeout=args.read_timeout, limits=read_limits) as read_client,
    ):
        try:
            health = await client.get("/healthz")
        except httpx.HTTPError as exc:
            raise SystemExit(f"{args.url}/healthz did not answer ({exc.__class__.__name__}), not starting")
        if not health.is_success:
            raise SystemExit(f"{args.url}/healthz answered {health.status_code}, not starting")

        print(f"Run {log.folder}: {args.rate:g} reports per second to {args.url}, times moved by {shift} s", flush=True)
        if args.read_rate > 0:
            print(f"  and {args.read_rate:g} reads per second to {args.read_url or args.url}", flush=True)
        stop_at = None
        if args.minutes is not None:
            stop_at = asyncio.get_running_loop().time() + args.minutes * 60
        ships = RecentShips()
        progress = asyncio.create_task(print_progress(stats, log, reads if args.read_rate > 0 else None))
        stop_reading = asyncio.Event()
        reading = None
        if args.read_rate > 0:
            reading = asyncio.create_task(
                read_loop(read_client, reads, args.read_rate, ships, args.positions_path, args.track_path,
                          stop_at, args.max_reads_in_flight, stop=stop_reading)
            )
        try:
            await replay(reports, client, log, stats, args.rate, args.max_in_flight, stop_at, ships=ships)
        finally:
            # Not cancelled: that would cut off the reads still waiting, and they would not be counted.
            stop_reading.set()
            if reading is not None:
                await reading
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


def zero_or_more(text: str) -> float:
    value = float(text)
    if not value >= 0:
        raise argparse.ArgumentTypeError("must be 0 or more")
    return value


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
    parser.add_argument("--timeout", type=positive(float), default=10, help="seconds to wait for one answer (default: %(default)s)")
    reading = parser.add_argument_group("reads from watch (infra #27)")
    reading.add_argument("--read-url", help="where watch answers (default: the same as --url)")
    reading.add_argument("--read-rate", type=zero_or_more, default=20, help="reads per second, 0 for none (default: %(default)s)")
    reading.add_argument(
        "--positions-path", default="/v1/positions", help="the latest positions of all ships (default: %(default)s)"
    )
    reading.add_argument(
        "--track-path", default="/v1/ships/{mmsi}/track", help="one ship's track (default: %(default)s)"
    )
    reading.add_argument("--read-timeout", type=positive(float), default=5, help="seconds to wait for one read (default: %(default)s)")
    reading.add_argument(
        "--max-reads-in-flight", type=positive(int), default=100, help="reads that may wait for an answer at once (default: %(default)s)"
    )
    args = parser.parse_args(argv)

    folder = os.path.normpath(os.path.join(args.out, datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")))
    log = Log(folder)
    stats = Stats()
    reads = ReadStats()
    try:
        asyncio.run(run(args, log, stats, reads))
    except KeyboardInterrupt:
        print("Stopped. Reports that were still waiting for an answer are not in accepted.tsv.", flush=True)
    except SetupError as error:
        parser.exit(2, f"Stopped: {error}\n")
    finally:
        log.close()
        if stats.sent == 0 and reads.sent == 0:
            # Nothing was sent, for example because ingest did not answer: no run to keep. Not a
            # return, which would swallow the reason why it stopped.
            shutil.rmtree(folder)
        else:
            print(
                f"Sent {stats.sent}, accepted {stats.accepted}, rejected {stats.rejected}, retries {stats.retries}, "
                f"unreadable {stats.unreadable}, paused {stats.paused_seconds:.0f} s. Lists in {folder}",
                flush=True,
            )
            if args.read_rate > 0:
                print(
                    f"Reads {reads.sent}, ok {reads.ok}, errors {reads.errors}, skipped {reads.skipped}, "
                    f"{latency_ms(reads.latencies)}",
                    flush=True,
                )
