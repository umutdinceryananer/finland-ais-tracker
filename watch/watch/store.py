"""Reads the positions that tracker saved. watch never writes: its role may only read (infra #22).

The tables are tracker's (its migrations/). watch reads these columns and nothing else:

    positions    mmsi, time, lat, lon, sog, cog, heading, nav_status
    ship_counts  mmsi

tracker may add tables and columns freely. Renaming or dropping one of these needs a watch that
no longer reads it first. A new one that watch reads needs a tracker with its migration first.
"""

import asyncio
import logging

import asyncpg

log = logging.getLogger("watch.store")

# The newest position of every ship. ship_counts has one row for each ship, and the primary key
# of positions starts with (mmsi, time), so this is one short index lookup for each ship and
# never reads the whole table.
LATEST = """
SELECT p.mmsi, p.time, p.lat, p.lon, p.sog, p.cog, p.heading, p.nav_status
FROM ship_counts s
CROSS JOIN LATERAL (
    SELECT mmsi, time, lat, lon, sog, cog, heading, nav_status
    FROM positions
    WHERE mmsi = s.mmsi
    ORDER BY time DESC, lat DESC, lon DESC
    LIMIT 1
) p
ORDER BY p.mmsi
"""

# One ship's positions of the $2 seconds up to its newest report, oldest first. The window ends
# at the ship's own newest report and not at the clock: a replayed recording runs ahead of the
# clock (loadgen's README), and a ship that went silent still has a track. If the window holds
# more than $3 positions, the newest $3 are kept.
TRACK = """
SELECT time, lat, lon, sog, cog, heading
FROM (
    SELECT time, lat, lon, sog, cog, heading
    FROM positions
    WHERE mmsi = $1
      AND time >= (SELECT max(time) FROM positions WHERE mmsi = $1) - $2::bigint
    ORDER BY time DESC, lat DESC, lon DESC
    LIMIT $3
) newest
ORDER BY time, lat, lon
"""


class Unavailable(Exception):
    """The database gave no answer in time. The caller answers 503 or keeps what it has."""


class Database:
    """A few PostgreSQL connections that are thrown away at the first sign of trouble.

    A machine that is hard-rebooted does not close its connections. A query on such a connection
    gets no answer at all, so every connect and every query has a timeout. A connection that
    failed or timed out is closed without waiting for the server, and the query is tried once
    more on a new connection, which goes to an instance that is still there (pg-r, infra #22).
    Reads change nothing, so trying again is always safe.
    """

    def __init__(self, dsn: str, size: int, timeout: float) -> None:
        self._dsn = dsn
        self._timeout = timeout
        self._slots = asyncio.Semaphore(size)
        self._idle: list[asyncpg.Connection] = []

    async def fetch(self, query: str, *args) -> list[asyncpg.Record]:
        # When every connection is busy, wait a little and then give up, so that an outage shows
        # as fast 503 answers and not as a growing pile of waiting requests.
        try:
            await asyncio.wait_for(self._slots.acquire(), timeout=self._timeout)
        except TimeoutError as exc:
            raise Unavailable("every database connection is busy") from exc
        try:
            return await self._fetch(query, args)
        finally:
            self._slots.release()

    async def _fetch(self, query: str, args: tuple) -> list[asyncpg.Record]:
        error: Exception | None = None
        for _ in range(2):
            conn = self._idle.pop() if self._idle else None
            try:
                if conn is None or conn.is_closed():
                    conn = await asyncpg.connect(
                        self._dsn, timeout=self._timeout, command_timeout=self._timeout
                    )
                rows = await conn.fetch(query, *args, timeout=self._timeout)
            except asyncpg.SyntaxOrAccessError:
                # The query itself is wrong for this database, for example a table that is not
                # there yet. The connection is fine, and trying again would not help.
                self._idle.append(conn)
                raise
            except Exception as exc:  # noqa: BLE001 - any other failure costs only this connection
                error = exc
                if conn is not None:
                    conn.terminate()
                continue
            self._idle.append(conn)
            return rows
        raise Unavailable(f"{type(error).__name__}: {error}") from error

    async def close(self) -> None:
        while self._idle:
            self._idle.pop().terminate()


def _ship(row) -> dict:
    return {"mmsi": row["mmsi"], **_position(row), "nav_status": row["nav_status"]}


def _position(row) -> dict:
    # sog and cog are 4-byte floats in the table. Rounding to AIS's own step of 0.1 keeps
    # 12.3 from coming out as 12.300000190734863.
    return {
        "time": row["time"],
        "lat": round(row["lat"], 6),
        "lon": round(row["lon"], 6),
        "sog": None if row["sog"] is None else round(row["sog"], 1),
        "cog": None if row["cog"] is None else round(row["cog"], 1),
        "heading": row["heading"],
    }


class PostgresStore:
    """The two reads of watch, each with its own connections, so that slow track queries never
    hold up the refresh of the latest positions."""

    def __init__(self, dsn: str, track_connections: int, timeout: float) -> None:
        self._latest = Database(dsn, size=1, timeout=timeout)
        self._tracks = Database(dsn, size=track_connections, timeout=timeout)
        self._tables_missing = False

    async def latest(self) -> list[dict]:
        """The newest position of every ship. No ships while tracker has not made its tables.

        watch and tracker are deployed on their own, so watch may well be the first of the two
        in a new database. That is no error: it has no ships until tracker has run its migration.
        """
        try:
            rows = await self._latest.fetch(LATEST)
        except asyncpg.UndefinedTableError:
            if not self._tables_missing:
                self._tables_missing = True
                log.warning("tracker's tables are not in the database yet, so there are no ships")
            return []
        if self._tables_missing:
            self._tables_missing = False
            log.info("tracker's tables are in the database now")
        return [_ship(row) for row in rows]

    async def track(self, mmsi: int, minutes: int, limit: int) -> list[dict]:
        """One ship's positions of the last `minutes` up to its newest report, oldest first."""
        try:
            rows = await self._tracks.fetch(TRACK, mmsi, minutes * 60, limit)
        except asyncpg.UndefinedTableError:
            return []
        return [_position(row) for row in rows]

    async def close(self) -> None:
        await self._latest.close()
        await self._tracks.close()
