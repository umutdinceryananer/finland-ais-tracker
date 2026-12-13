"""The positions table and the per-ship counter.

A report is saved once. The key is MMSI, time and position, which is the
primary key of `positions`. The row and the counter are written in one
transaction, so a retry cannot count a report that was not saved.
"""

import json
from pathlib import Path

import asyncpg

MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"

# The number of the PostgreSQL advisory lock that a migration holds while it runs.
MIGRATION_LOCK = 8801

# Where a report can come from. ingest takes no other.
SOURCES = ("recording", "live")

# How long a migration may wait for a table. While it waits, everything else that needs the table
# waits behind it, and a backup holds every table as long as it runs.
MIGRATION_LOCK_TIMEOUT = "5s"

INSERT_POSITION = """
INSERT INTO positions (mmsi, time, lat, lon, sog, cog, heading, source, nav_status)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
ON CONFLICT DO NOTHING
RETURNING 1
"""

INSERT_COUNT = """
INSERT INTO ship_counts (mmsi, reports) VALUES ($1, 1)
ON CONFLICT (mmsi) DO UPDATE SET reports = ship_counts.reports + 1
"""


class InvalidReport(ValueError):
    """The message is not a position report. Retrying it would not help."""


def parse_report(body: bytes) -> dict:
    """Reads the JSON body ingest publishes. Extra fields are ignored."""
    try:
        data = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InvalidReport("body is not JSON") from exc
    if not isinstance(data, dict):
        raise InvalidReport("body is not an object")

    try:
        report = {
            "mmsi": int(data["mmsi"]),
            "time": int(data["time"]),
            "lat": float(data["lat"]),
            "lon": float(data["lon"]),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise InvalidReport("mmsi, time, lat and lon are required") from exc

    if not (-90 <= report["lat"] <= 90 and -180 <= report["lon"] <= 180):
        raise InvalidReport("position is out of range")

    ranges = {"sog": (0, 102.3), "cog": (0, 360)}
    for key, (low, high) in ranges.items():
        if data.get(key) is not None:
            try:
                value = float(data[key])
            except (TypeError, ValueError) as exc:
                raise InvalidReport(f"{key} is not a number") from exc
            if not low <= value <= high:
                raise InvalidReport(f"{key} is out of range")
            report[key] = value
    if data.get("heading") is not None:
        try:
            heading = int(data["heading"])
        except (TypeError, ValueError) as exc:
            raise InvalidReport("heading is not an integer") from exc
        if not -32768 <= heading <= 32767:
            raise InvalidReport("heading does not fit the column")
        report["heading"] = heading
    # A source that tracker does not know is no reason to lose the position.
    if data.get("source") in SOURCES:
        report["source"] = data["source"]
    # Nor is a status that AIS does not have. type() and not isinstance(), because True is an int.
    if type(data.get("navStat")) is int and 0 <= data["navStat"] <= 15:
        report["nav_status"] = data["navStat"]
    return report


def _statements(sql: str) -> list[str]:
    return [part.strip() for part in sql.split(";") if part.strip()]


async def migrate(conn: asyncpg.Connection, directory: Path = MIGRATIONS) -> list[str]:
    """Applies each new SQL file. Returns the names that were applied now.

    Only one migration runs at a time. A second one waits for the lock and then finds nothing
    left to apply, where it would otherwise try to make the same tables.
    """
    await conn.execute("SELECT pg_advisory_lock($1)", MIGRATION_LOCK)
    try:
        return await _apply_new(conn, directory)
    finally:
        await conn.execute("SELECT pg_advisory_unlock($1)", MIGRATION_LOCK)


async def _apply_new(conn: asyncpg.Connection, directory: Path) -> list[str]:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            name text PRIMARY KEY,
            applied_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    applied = []
    for path in sorted(directory.glob("*.sql")):
        already = await conn.fetchval(
            "SELECT 1 FROM schema_migrations WHERE name = $1", path.name
        )
        if already:
            continue
        statements = _statements(path.read_text(encoding="utf-8"))
        # The whole file and its name, or nothing. A table that is there already, made by hand,
        # stops the migration with an error: the rest of the file would otherwise never run.
        async with conn.transaction():
            await conn.execute(f"SET LOCAL lock_timeout = '{MIGRATION_LOCK_TIMEOUT}'")
            for statement in statements:
                await conn.execute(statement)
            await conn.execute(
                "INSERT INTO schema_migrations (name) VALUES ($1)", path.name
            )
        applied.append(path.name)
    return applied


async def save_report(conn: asyncpg.Connection, report: dict) -> bool:
    """Inserts the position and, only then, increments the counter.

    Returns True when this call stored a new position. A conflict stores
    nothing and leaves the counter unchanged. Both writes commit together.
    """
    async with conn.transaction():
        inserted = await conn.fetchval(
            INSERT_POSITION,
            report["mmsi"],
            report["time"],
            report["lat"],
            report["lon"],
            report.get("sog"),
            report.get("cog"),
            report.get("heading"),
            report.get("source"),
            report.get("nav_status"),
        )
        if inserted:
            await conn.execute(INSERT_COUNT, report["mmsi"])
    return inserted is not None
