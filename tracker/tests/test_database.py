"""What tracker writes to PostgreSQL and how its migrations run, without RabbitMQ.

The pipeline has a PostgreSQL next to the test job and no RabbitMQ, so these are the tests of
the database that run there. test_save_once.py sends the same reports through a real queue, on
a laptop.
"""

import asyncio
import json
import logging
import os
import time
import uuid

import asyncpg
import pytest

from tracker import config, store
from tracker import migrate as migrate_command
from tracker.config import database_url
from tracker.consumer import handle_message
from tracker.metrics import Metrics
from tracker.store import MIGRATIONS, migrate

ALL_MIGRATIONS = sorted(path.name for path in MIGRATIONS.glob("*.sql"))
# What a database has after all of them, with the table that lists them.
TABLES = ["positions", "schema_migrations", "ship_counts"]


class FakeMessage:
    def __init__(self, report: dict, headers: dict | None = None):
        self.body = json.dumps(report).encode()
        self.headers = headers or {}
        self.acked = False
        self.requeued = None

    async def ack(self):
        self.acked = True

    async def nack(self, requeue=True):
        self.requeued = requeue


def _postgres_up() -> bool:
    """True when the test database answers.

    On a laptop the tests that need it are skipped without it. In the pipeline a skip would
    hide a broken set-up, so there the tests wait for the database and fail if it never comes.
    """

    async def ping():
        conn = await asyncpg.connect(database_url(), timeout=3)
        await conn.close()

    in_pipeline = bool(os.environ.get("CI"))
    give_up_at = time.monotonic() + (60 if in_pipeline else 0)
    while True:
        try:
            asyncio.run(ping())
            return True
        except Exception:
            if time.monotonic() < give_up_at:
                time.sleep(2)
            elif in_pipeline:
                raise
            else:
                return False


needs_postgres = pytest.mark.skipif(
    not _postgres_up(), reason="start PostgreSQL with docker compose up -d --wait"
)


async def _saved(reports: list[dict]) -> tuple[list[FakeMessage], int, int | None]:
    """Hands the reports of one ship to tracker, one after the other, as RabbitMQ would.
    Returns the messages, the ship's rows in positions and its count in ship_counts."""
    mmsi = reports[0]["mmsi"]
    pool = await asyncpg.create_pool(database_url(), min_size=1, max_size=2)
    try:
        async with pool.acquire() as conn:
            await migrate(conn)
            await conn.execute("DELETE FROM positions WHERE mmsi = $1", mmsi)
            await conn.execute("DELETE FROM ship_counts WHERE mmsi = $1", mmsi)
        messages = [FakeMessage(report) for report in reports]
        metrics = Metrics()
        for message in messages:
            await handle_message(pool, message, metrics)
        async with pool.acquire() as conn:
            positions = await conn.fetchval("SELECT count(*) FROM positions WHERE mmsi = $1", mmsi)
            counted = await conn.fetchval("SELECT reports FROM ship_counts WHERE mmsi = $1", mmsi)
    finally:
        await pool.close()
    return messages, positions, counted


@needs_postgres
def test_a_report_that_comes_twice_is_saved_once():
    report = {"mmsi": 230123461, "time": 1730800000, "lat": 59.95, "lon": 24.9, "sog": 11.2}

    messages, positions, counted = asyncio.run(_saved([report, report]))

    # Both are acknowledged: the second one is a copy, not a failure.
    assert all(message.acked for message in messages)
    assert positions == 1
    assert counted == 1


@needs_postgres
def test_two_positions_at_the_same_time_are_both_kept():
    first = {"mmsi": 230123462, "time": 1730800001, "lat": 59.0, "lon": 24.0}
    second = {**first, "lat": 60.0}

    messages, positions, counted = asyncio.run(_saved([first, second]))

    assert all(message.acked for message in messages)
    assert positions == 2
    assert counted == 2


@needs_postgres
def test_the_saved_row_has_the_columns_that_watch_reads():
    report = {
        "mmsi": 230123463,
        "time": 1730800002,
        "lat": 59.95,
        "lon": 24.9,
        "sog": 11.2,
        "cog": 90.5,
        "heading": 511,
        "source": "recording",
    }

    async def run():
        await _saved([report])
        conn = await asyncpg.connect(database_url())
        try:
            return await conn.fetchrow(
                "SELECT mmsi, time, lat, lon, sog, cog, heading FROM positions WHERE mmsi = $1",
                report["mmsi"],
            )
        finally:
            await conn.close()

    row = asyncio.run(run())

    assert (row["mmsi"], row["time"]) == (230123463, 1730800002)
    assert (row["lat"], row["lon"]) == (59.95, 24.9)
    assert row["sog"] == pytest.approx(11.2, abs=1e-5)
    assert row["cog"] == pytest.approx(90.5, abs=1e-5)
    assert row["heading"] == 511


@needs_postgres
def test_the_source_is_saved_and_the_version_before_still_saves_without_it():
    """That version runs on the new table during a deploy, and for good after a rollback."""
    report = {"mmsi": 230123464, "time": 1730800003, "lat": 59.95, "lon": 24.9, "source": "live"}

    async def run():
        await _saved([report])
        conn = await asyncpg.connect(database_url())
        try:
            await conn.execute(
                "INSERT INTO positions (mmsi, time, lat, lon, sog, cog, heading)"
                " VALUES ($1, $2, 59.96, 24.9, 11.2, 90.5, 511)",
                report["mmsi"],
                report["time"] + 1,
            )
            rows = await conn.fetch(
                "SELECT source FROM positions WHERE mmsi = $1 ORDER BY time", report["mmsi"]
            )
        finally:
            await conn.close()
        return [row["source"] for row in rows]

    assert asyncio.run(run()) == ["live", None]


@needs_postgres
def test_the_ships_status_is_saved_and_the_version_before_still_saves_without_it():
    report = {"mmsi": 230123466, "time": 1730800005, "lat": 59.95, "lon": 24.9, "navStat": 5}

    async def run():
        await _saved([report])
        conn = await asyncpg.connect(database_url())
        try:
            await conn.execute(
                "INSERT INTO positions (mmsi, time, lat, lon, sog, cog, heading, source)"
                " VALUES ($1, $2, 59.96, 24.9, 11.2, 90.5, 511, 'live')",
                report["mmsi"],
                report["time"] + 1,
            )
            rows = await conn.fetch(
                "SELECT nav_status FROM positions WHERE mmsi = $1 ORDER BY time", report["mmsi"]
            )
        finally:
            await conn.close()
        return [row["nav_status"] for row in rows]

    assert asyncio.run(run()) == [5, None]


@needs_postgres
def test_a_report_with_a_request_id_is_logged_with_it(caplog):
    report = {"mmsi": 230123465, "time": 1730800004, "lat": 59.95, "lon": 24.9}

    async def run():
        pool = await asyncpg.create_pool(database_url(), min_size=1, max_size=2)
        try:
            async with pool.acquire() as conn:
                await migrate(conn)
                await conn.execute("DELETE FROM positions WHERE mmsi = $1", report["mmsi"])
                await conn.execute("DELETE FROM ship_counts WHERE mmsi = $1", report["mmsi"])
            for _ in range(2):  # the second time, as a copy that comes again
                await handle_message(pool, FakeMessage(report, {"x-request-id": "demo-1"}), Metrics())
        finally:
            await pool.close()

    with caplog.at_level(logging.INFO, logger="tracker"):
        asyncio.run(run())

    assert [r.getMessage() for r in caplog.records if "demo-1" in r.getMessage()] == [
        "request demo-1: report 230123465:1730800004 saved",
        "request demo-1: report 230123465:1730800004 was there already, not saved again",
    ]


@pytest.fixture
def empty_schema():
    """The address of the test database with a schema of its own that has nothing in it, so a
    migration starts from the beginning. The schema is dropped after the test."""
    name = f"test_{uuid.uuid4().hex[:12]}"
    address = database_url()

    async def execute(statement: str) -> None:
        conn = await asyncpg.connect(address)
        try:
            await conn.execute(statement)
        finally:
            await conn.close()

    asyncio.run(execute(f"CREATE SCHEMA {name}"))
    # asyncpg hands an address parameter that it does not know to PostgreSQL as a setting.
    yield name, f"{address}{'&' if '?' in address else '?'}search_path={name}"
    asyncio.run(execute(f"DROP SCHEMA {name} CASCADE"))


async def _tables(address: str, schema: str) -> list[str]:
    conn = await asyncpg.connect(address)
    try:
        rows = await conn.fetch("SELECT tablename FROM pg_tables WHERE schemaname = $1", schema)
    finally:
        await conn.close()
    return sorted(row["tablename"] for row in rows)


@needs_postgres
def test_a_migration_is_applied_once(empty_schema):
    schema, address = empty_schema

    async def run():
        conn = await asyncpg.connect(address)
        try:
            return await migrate(conn), await migrate(conn)
        finally:
            await conn.close()

    first, second = asyncio.run(run())

    assert first == ALL_MIGRATIONS
    assert second == []
    assert asyncio.run(_tables(address, schema)) == TABLES


@needs_postgres
def test_two_migrations_at_once_do_not_collide(empty_schema):
    schema, address = empty_schema

    async def one():
        conn = await asyncpg.connect(address)
        try:
            return await migrate(conn)
        finally:
            await conn.close()

    async def run():
        return await asyncio.gather(one(), one(), one())

    applied = asyncio.run(run())

    # Each file was applied by exactly one of the three.
    assert sorted(name for names in applied for name in names) == ALL_MIGRATIONS
    assert "positions" in asyncio.run(_tables(address, schema))


@needs_postgres
def test_the_migrate_command_makes_the_tables(empty_schema, monkeypatch):
    schema, address = empty_schema
    monkeypatch.setenv("DATABASE_URL", address)

    asyncio.run(migrate_command.main())
    asyncio.run(migrate_command.main())  # A second deploy of the same commit changes nothing.

    assert asyncio.run(_tables(address, schema)) == TABLES


@needs_postgres
def test_a_table_made_by_hand_stops_the_migration_and_nothing_is_recorded(empty_schema):
    schema, address = empty_schema

    async def run():
        conn = await asyncpg.connect(address)
        try:
            await conn.execute("CREATE TABLE positions (mmsi integer)")
            with pytest.raises(asyncpg.DuplicateTableError):
                await migrate(conn)
            return await conn.fetchval("SELECT count(*) FROM schema_migrations")
        finally:
            await conn.close()

    # Recorded as applied, the file's later tables, ship_counts, would never be made.
    assert asyncio.run(run()) == 0
    assert asyncio.run(_tables(address, schema)) == ["positions", "schema_migrations"]


@needs_postgres
def test_a_migration_does_not_wait_long_for_a_table_in_use(empty_schema, monkeypatch, tmp_path):
    """While it waits, every report that tracker wants to save waits behind it."""
    _, address = empty_schema
    monkeypatch.setattr(store, "MIGRATION_LOCK_TIMEOUT", "200ms")
    (tmp_path / "002_source.sql").write_text("ALTER TABLE positions ADD COLUMN source text;")

    async def run():
        conn = await asyncpg.connect(address)
        backup = await asyncpg.connect(address)
        try:
            await conn.execute("CREATE TABLE positions (mmsi integer)")
            async with backup.transaction():
                await backup.execute("LOCK TABLE positions IN ACCESS SHARE MODE")  # as pg_dump does
                with pytest.raises(asyncpg.LockNotAvailableError):
                    await migrate(conn, tmp_path)
            return await migrate(conn, tmp_path)  # the backup is done
        finally:
            await backup.close()
            await conn.close()

    assert asyncio.run(run()) == ["002_source.sql"]


def test_the_migrate_command_waits_for_a_database_that_fails_over(monkeypatch):
    attempts = []

    async def connect(address, timeout):
        attempts.append(address)
        if len(attempts) < 3:
            raise ConnectionRefusedError("the primary is changing")
        return "a connection"

    monkeypatch.setattr(migrate_command.asyncpg, "connect", connect)
    monkeypatch.setattr(migrate_command, "CONNECT_EVERY", 0)

    assert asyncio.run(migrate_command.connect()) == "a connection"
    assert len(attempts) == 3


def test_the_migrate_command_gives_up_on_a_database_that_stays_away(monkeypatch):
    async def connect(address, timeout):
        raise ConnectionRefusedError("nothing listens there")

    monkeypatch.setattr(migrate_command.asyncpg, "connect", connect)
    monkeypatch.setattr(migrate_command, "CONNECT_FOR", 0)

    with pytest.raises(ConnectionRefusedError):
        asyncio.run(migrate_command.connect())


def test_tracker_migrates_on_start_unless_told_not_to(monkeypatch):
    monkeypatch.delenv("MIGRATE_ON_START", raising=False)
    assert config.migrate_on_start()

    monkeypatch.setenv("MIGRATE_ON_START", "0")
    assert not config.migrate_on_start()
