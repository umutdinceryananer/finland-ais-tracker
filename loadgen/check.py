"""Checks a run against the database: every report that ingest accepted is saved, each once.

    loadgen check runs/<run>

This is the test of the write path (infra #28). After a run the load generator knows what ingest
accepted, accepted.tsv, and tracker's database knows what was saved. They must agree:

- Every key in accepted.tsv is a row in `positions`. A key that is not there is a lost report.
- For every ship of the run, the counter in `ship_counts` equals the ship's rows in `positions`.
  tracker counts a report in the transaction that saves it. So a counter above the rows means
  that a report was counted twice, and a counter below them that one was saved without its count.

The key is the ship, the time and the position, as tracker saves it (recording.py). A report that
is in the list twice, a copy in the recording or a retry that ingest accepted twice, is one key and
must be one row. The check only reads, and either PostgreSQL instance can answer it.
"""

import argparse
import asyncio
import os
import sys
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable
from urllib.parse import urlsplit

import asyncpg

Key = tuple[int, int, float, float]  # mmsi, time, lat, lon

# Keys asked for in one query.
BATCH = 5000

# The check must never change the database, whatever role its address has.
READ_ONLY = {"default_transaction_read_only": "on"}

MISSING = """
SELECT k.mmsi, k.time, k.lat, k.lon
FROM unnest($1::integer[], $2::bigint[], $3::double precision[], $4::double precision[])
     AS k(mmsi, time, lat, lon)
WHERE NOT EXISTS (
    SELECT 1 FROM positions p
    WHERE p.mmsi = k.mmsi AND p.time = k.time AND p.lat = k.lat AND p.lon = k.lon
)
"""

# One statement sees the database at one moment. So a ship's counter and its rows agree here
# even while tracker is still saving.
COUNTERS = """
SELECT s.mmsi, c.reports, saved.rows
FROM unnest($1::integer[]) AS s(mmsi)
LEFT JOIN ship_counts c ON c.mmsi = s.mmsi
CROSS JOIN LATERAL (SELECT count(*) AS rows FROM positions p WHERE p.mmsi = s.mmsi) AS saved
WHERE COALESCE(c.reports, 0) <> saved.rows
ORDER BY s.mmsi
"""


@dataclass
class Accepted:
    lines: int = 0  # reports in accepted.tsv
    unreadable: int = 0  # lines that are cut off, as after a crash in the middle of a write
    keys: set[Key] = field(default_factory=set)


@dataclass
class Result:
    lost: list[Key]  # accepted, and not in positions
    counters: list[tuple[int, int | None, int]]  # mmsi, its counter, its rows, where they differ

    @property
    def ok(self) -> bool:
        return not self.lost and not self.counters


def read_accepted(path: str) -> Accepted:
    """Reads the keys of the accepted reports, as replay.Log wrote them."""
    accepted = Accepted()
    with open(path, encoding="utf-8") as lines:
        header = lines.readline().rstrip("\n").split("\t")
        if header[:4] != ["mmsi", "time", "lat", "lon"]:
            raise ValueError(f"{path} does not start with the columns mmsi, time, lat and lon")
        for line in lines:
            columns = line.rstrip("\n").split("\t")
            try:
                if len(columns) != len(header):
                    raise ValueError("cut off")
                key = (int(columns[0]), int(columns[1]), float(columns[2]), float(columns[3]))
            except ValueError:
                accepted.unreadable += 1
                continue
            accepted.lines += 1
            accepted.keys.add(key)
    return accepted


async def missing(conn: asyncpg.Connection, keys: Iterable[Key]) -> list[Key]:
    """The keys that are not in positions."""
    keys = sorted(keys)
    lost: list[Key] = []
    for start in range(0, len(keys), BATCH):
        batch = keys[start : start + BATCH]
        rows = await conn.fetch(MISSING, *([key[column] for key in batch] for column in range(4)))
        lost.extend((row["mmsi"], row["time"], row["lat"], row["lon"]) for row in rows)
    return lost


async def wrong_counters(conn: asyncpg.Connection, ships: Iterable[int]) -> list[tuple[int, int | None, int]]:
    """The ships whose counter is not the number of their rows."""
    ships = sorted(ships)
    wrong: list[tuple[int, int | None, int]] = []
    for start in range(0, len(ships), BATCH):
        rows = await conn.fetch(COUNTERS, ships[start : start + BATCH])
        wrong.extend((row["mmsi"], row["reports"], row["rows"]) for row in rows)
    return wrong


async def check(
    conn: asyncpg.Connection,
    keys: set[Key],
    wait: float = 60.0,
    every: float = 5.0,
    say: Callable[[str], None] = print,
) -> Result:
    """Looks for every key. What is not there yet gets `wait` seconds: right after a run tracker
    may still be saving the last reports from the queue."""
    give_up_at = time.monotonic() + wait
    lost = await missing(conn, keys)
    while lost and time.monotonic() < give_up_at:
        say(f"  {len(lost)} are not in the database yet, looking again in {every:g} s")
        await asyncio.sleep(every)
        lost = await missing(conn, lost)
    return Result(lost, await wrong_counters(conn, {key[0] for key in keys}))


def where(address: str) -> str:
    """The database of an address, without its password, for the output."""
    parts = urlsplit(address)
    return f"database {parts.path.lstrip('/') or '?'} at {parts.hostname}:{parts.port or 5432}"


async def _run(address: str, keys: set[Key], wait: float) -> Result:
    conn = await asyncpg.connect(
        address,
        timeout=10,
        command_timeout=120,
        server_settings=READ_ONLY,
    )
    try:
        return await check(conn, keys, wait)
    finally:
        await conn.close()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="loadgen check", description=__doc__.split("\n")[0])
    parser.add_argument("run", help="the folder of the run, with its accepted.tsv")
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL"),
        help="tracker's database. Better given in the environment variable DATABASE_URL, "
        "so that its password is not on the command line",
    )
    parser.add_argument(
        "--wait",
        type=float,
        default=60,
        help="seconds to wait for reports that are not saved yet (default: %(default)s)",
    )
    args = parser.parse_args(argv)
    if not args.database_url:
        parser.error("set DATABASE_URL or give --database-url")

    try:
        accepted = read_accepted(os.path.join(args.run, "accepted.tsv"))
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc))
    ships = {key[0] for key in accepted.keys}
    print(
        f"Run {args.run}: {accepted.lines} accepted reports, {len(accepted.keys)} different ones "
        f"from {len(ships)} ships, against the {where(args.database_url)}",
        flush=True,
    )
    if accepted.unreadable:
        print(f"  {accepted.unreadable} lines of the list are cut off and left out", flush=True)
    if not accepted.keys:
        raise SystemExit("The list has no reports, so there is nothing to check.")

    try:
        result = asyncio.run(_run(args.database_url, accepted.keys, args.wait))
    except (OSError, asyncio.TimeoutError, asyncpg.PostgresError) as exc:
        raise SystemExit(f"The database did not answer the check: {exc.__class__.__name__}: {exc}")

    lost_list = os.path.join(args.run, "missing.tsv")
    if result.lost:
        with open(lost_list, "w", encoding="utf-8") as out:
            out.write("mmsi\ttime\tlat\tlon\n")
            out.writelines(f"{mmsi}\t{time_}\t{lat!r}\t{lon!r}\n" for mmsi, time_, lat, lon in result.lost)
        print(f"LOST: {len(result.lost)} accepted reports are not in the database. They are in {lost_list}")
    elif os.path.exists(lost_list):
        os.remove(lost_list)  # from a check before this one, when tracker was still saving
    if result.counters:
        print(f"COUNTED WRONG: {len(result.counters)} ships have a counter that is not the number of their saved reports:")
        for mmsi, counter, rows in result.counters[:20]:
            print(f"  {mmsi}: counter {counter}, saved {rows}")
        if len(result.counters) > 20:
            print(f"  and {len(result.counters) - 20} more")
    if result.ok:
        print(f"OK: all {len(accepted.keys)} are in the database, and every ship's counter is the number of its saved reports.")
    sys.exit(0 if result.ok else 1)
