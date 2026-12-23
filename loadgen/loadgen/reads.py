"""Reads from watch's read API next to the writes (infra issue #27).

The stated load is 50 writes and 20 reads per second (p. 3). One read starts every 1/rate seconds,
in turns the latest positions of all ships and the track of one ship that the replay sent a report
for a moment ago, so the ship is there to read. A read is counted with its answer and how long it
took, and never sent again: reads change nothing, so a failed one is just a failed read.
"""

import asyncio
import collections
import random
import statistics
import time
from dataclasses import dataclass, field

import httpx


@dataclass
class ReadStats:
    sent: int = 0
    ok: int = 0  # answered with a 2xx
    errors: int = 0  # answered with something else, or not answered in time
    skipped: int = 0  # not started, because max_in_flight reads were still waiting
    in_flight: int = 0
    latencies: list[float] = field(default_factory=list)  # seconds, of every read answered with a 2xx


class RecentShips:
    """The MMSIs of the last reports that the replay sent."""

    def __init__(self, size: int = 1000):
        self._ships: collections.deque[int] = collections.deque(maxlen=size)

    def add(self, mmsi: int) -> None:
        self._ships.append(mmsi)

    def pick(self, rng: random.Random) -> int | None:
        return self._ships[rng.randrange(len(self._ships))] if self._ships else None


async def read_one(client: httpx.AsyncClient, path: str, stats: ReadStats) -> None:
    """Sends one read. read_loop has already counted it as sent and waiting."""
    start = time.monotonic()
    try:
        answer = await client.get(path)
    except Exception:  # no answer in time, no connection, or anything else: a failed read
        stats.errors += 1
    else:
        if answer.is_success:
            stats.ok += 1
            stats.latencies.append(time.monotonic() - start)
        else:
            stats.errors += 1
    finally:
        stats.in_flight -= 1


async def read_loop(
    client: httpx.AsyncClient,
    stats: ReadStats,
    rate: float,
    ships: RecentShips,
    positions_path: str = "/v1/positions",
    track_path: str = "/v1/ships/{mmsi}/track",
    stop_at: float | None = None,
    max_in_flight: int = 100,
    rng: random.Random | None = None,
    stop: asyncio.Event | None = None,
) -> None:
    """Starts one read every 1/rate seconds until stop_at or until stop is set, then waits for the
    reads that are still waiting for an answer, so that every read ends up counted.

    A read that has not started because max_in_flight reads are still waiting is counted as
    skipped, so a slow watch shows up in the numbers instead of piling up connections. After a
    stall the reads go on at the stated rate instead of catching up in a burst.
    """
    loop = asyncio.get_running_loop()
    rng = rng or random.Random()
    tasks: set[asyncio.Task] = set()
    interval = 1 / rate
    next_due = loop.time()
    turn = 0
    try:
        while (stop_at is None or loop.time() < stop_at) and not (stop is not None and stop.is_set()):
            wait = next_due - loop.time()
            if wait > 0:
                await asyncio.sleep(wait)
            next_due += interval
            if loop.time() - next_due > 1:
                next_due = loop.time()
            mmsi = ships.pick(rng) if turn % 2 else None
            turn += 1
            path = track_path.format(mmsi=mmsi) if mmsi is not None else positions_path
            if stats.in_flight >= max_in_flight:
                stats.skipped += 1
                continue
            # Counted here and not in read_one, because a task starts only at the next await.
            stats.sent += 1
            stats.in_flight += 1
            task = asyncio.create_task(read_one(client, path, stats))
            tasks.add(task)
            task.add_done_callback(tasks.discard)
    finally:
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


def latency_ms(latencies: list[float]) -> str:
    """p50, p95 and the slowest of the given read times, in milliseconds."""
    if not latencies:
        return "p50 -  p95 -  max -"
    ordered = sorted(latencies)
    p95 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]
    return f"p50 {statistics.median(ordered) * 1000:.0f} ms  p95 {p95 * 1000:.0f} ms  max {ordered[-1] * 1000:.0f} ms"
