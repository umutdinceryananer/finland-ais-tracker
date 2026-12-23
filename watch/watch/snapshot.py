"""The latest position of every ship, held in memory and read again every few seconds.

/v1/positions is answered from here and never from the database. So it costs the same however
many read it, and it keeps answering while the database fails over (infra docs/decisions.md,
Reads during failover). The positions then stay as they were at the last read, and "read_at" in
the answer says when that was.
"""

import asyncio
import gzip
import json
import logging
import time
from dataclasses import dataclass

from .metrics import Metrics

log = logging.getLogger("watch.snapshot")


@dataclass(frozen=True)
class Answer:
    """The answer of /v1/positions, made once for everyone who asks until the next read."""

    body: bytes
    gzipped: bytes
    read_at: int
    ships: int


class Snapshot:
    def __init__(self, store, metrics: Metrics) -> None:
        self._store = store
        self._metrics = metrics
        self._failing_since: float | None = None
        # None until the first read that worked. After that there is always an answer.
        self.answer: Answer | None = None

    async def refresh(self) -> bool:
        """Reads the positions once. If that fails, keeps the ones it has and returns False."""
        started = time.monotonic()
        try:
            ships = await self._store.latest()
        except Exception as exc:  # noqa: BLE001 - whatever went wrong, the next read may work
            self._metrics.read_duration.observe(time.monotonic() - started)
            self._metrics.read_failures.inc()
            # One line when it starts and one when it is over, not one every two seconds.
            if self._failing_since is None:
                self._failing_since = started
                log.warning(
                    "the latest positions could not be read, so they stay as they are: %s: %s",
                    type(exc).__name__,
                    exc,
                )
            return False

        now = int(time.time())
        body = json.dumps({"read_at": now, "ships": ships}, separators=(",", ":")).encode()
        self.answer = Answer(body, gzip.compress(body, compresslevel=6, mtime=0), now, len(ships))

        self._metrics.read_duration.observe(time.monotonic() - started)
        self._metrics.ships.set(len(ships))
        self._metrics.read_at.set(now)
        if ships:
            self._metrics.newest_report.set(max(ship["time"] for ship in ships))
        if self._failing_since is not None:
            log.info(
                "the latest positions are read again, after %.0f s",
                time.monotonic() - self._failing_since,
            )
            self._failing_since = None
        return True

    async def run(self, interval: float) -> None:
        """Reads the positions every `interval` seconds, for as long as watch runs."""
        while True:
            started = time.monotonic()
            await self.refresh()
            await asyncio.sleep(max(0.0, interval - (time.monotonic() - started)))
