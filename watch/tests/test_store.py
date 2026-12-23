"""The two queries and the connections, against a real PostgreSQL.

These tests need TEST_DATABASE_URL: the address of a database that they may fill and empty, as a
user that may make tables and roles. The pipeline gives them a PostgreSQL of their own
(.gitlab-ci.yml). Without the variable they are skipped, so that the other tests still run on a
laptop that has no database (README, Tests).
"""

import asyncio
import os
import time
import urllib.parse

import asyncpg
import pytest

from watch.store import Database, PostgresStore, Unavailable

pytestmark = pytest.mark.anyio

URL = os.environ.get("TEST_DATABASE_URL")

# tracker's tables, copied from its migrations/, without the columns that
# watch does not read. watch reads them and never
# makes them. When tracker changes a column that watch reads, this copy changes with it.
TABLES = """
CREATE TABLE positions (
    mmsi     integer          NOT NULL,
    time     bigint           NOT NULL,
    lat      double precision NOT NULL,
    lon      double precision NOT NULL,
    sog      real,
    cog      real,
    heading  smallint,
    saved_at timestamptz      NOT NULL DEFAULT now(),
    nav_status smallint,
    PRIMARY KEY (mmsi, time, lat, lon)
);
CREATE TABLE ship_counts (
    mmsi    integer PRIMARY KEY,
    reports bigint  NOT NULL
);
"""


# Set when the PostgreSQL did not come up in time, so that only one test waits for it.
gave_up = False


async def connect_when_up(url: str) -> asyncpg.Connection:
    """The pipeline's PostgreSQL may still be starting when the first test runs, so that test
    waits up to 30 s for it. If it is not up by then, it never started: the top of the job's
    log shows why, and the other tests fail at once instead of waiting 30 s each."""
    global gave_up
    deadline = time.monotonic() + (0 if gave_up else 30)
    while True:
        try:
            return await asyncpg.connect(url, timeout=5)
        except (
            OSError,
            TimeoutError,
            asyncpg.PostgresConnectionError,
            asyncpg.CannotConnectNowError,
        ):
            if time.monotonic() > deadline:
                gave_up = True
                raise
            await asyncio.sleep(0.5)


@pytest.fixture
async def admin():
    """A connection that may write, to a database with tracker's tables and nothing in them."""
    if not URL:
        if os.environ.get("CI"):
            pytest.fail("the pipeline has to set TEST_DATABASE_URL, or the queries go untested")
        pytest.skip("TEST_DATABASE_URL is not set")
    conn = await connect_when_up(URL)
    await conn.execute("DROP TABLE IF EXISTS positions, ship_counts")
    await conn.execute(TABLES)
    yield conn
    await conn.close()


@pytest.fixture
async def store(admin):
    store = PostgresStore(URL, track_connections=2, timeout=5)
    yield store
    await store.close()


async def save(
    conn, mmsi, time, lat=59.5, lon=24.7, sog=None, cog=None, heading=None, nav_status=None
) -> None:
    """Saves one report the way tracker does: the position, and one more on the ship's counter."""
    await conn.execute(
        "INSERT INTO positions (mmsi, time, lat, lon, sog, cog, heading, nav_status) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
        mmsi,
        time,
        lat,
        lon,
        sog,
        cog,
        heading,
        nav_status,
    )
    await conn.execute(
        "INSERT INTO ship_counts (mmsi, reports) VALUES ($1, 1) "
        "ON CONFLICT (mmsi) DO UPDATE SET reports = ship_counts.reports + 1",
        mmsi,
    )


async def test_latest_is_the_newest_report_of_each_ship(admin, store):
    await save(admin, 276222222, 900, 59.9, 25.1)
    await save(admin, 230111111, 1000, 59.40, 24.70, sog=11.2, cog=87.5, heading=88)
    await save(admin, 230111111, 1060, 59.4123456789, 24.75, sog=12.3, cog=88.0, heading=89, nav_status=5)
    await save(admin, 230111111, 1030, 59.41, 24.72, sog=11.9, cog=87.9, heading=88)

    first, second = await store.latest()
    # 12.3 is 12.300000190734863 in the table's 4-byte column, and comes out as 12.3.
    assert first == {
        "mmsi": 230111111,
        "time": 1060,
        "lat": 59.412346,
        "lon": 24.75,
        "sog": 12.3,
        "cog": 88.0,
        "heading": 89,
        "nav_status": 5,
    }
    assert second == {
        "mmsi": 276222222,
        "time": 900,
        "lat": 59.9,
        "lon": 25.1,
        "sog": None,
        "cog": None,
        "heading": None,
        "nav_status": None,
    }


async def test_latest_of_two_reports_with_the_same_time_is_always_the_same_one(admin, store):
    # The recording has such pairs: one ship, one second, two positions. tracker saves both,
    # because the position is part of its key (infra #10).
    await save(admin, 230111111, 1000, 59.42, 24.60)
    await save(admin, 230111111, 1000, 59.40, 24.70)
    await save(admin, 230111111, 1000, 59.42, 24.65)

    [ship] = await store.latest()
    assert (ship["lat"], ship["lon"]) == (59.42, 24.65)


async def test_latest_leaves_out_a_ship_whose_positions_are_gone(admin, store):
    await admin.execute("INSERT INTO ship_counts (mmsi, reports) VALUES (219333333, 4)")
    await save(admin, 230111111, 1000)

    assert [ship["mmsi"] for ship in await store.latest()] == [230111111]


async def test_track_is_the_time_up_to_the_ships_own_newest_report(admin, store):
    for when in (1000, 4000, 4300, 4590, 4600):
        await save(admin, 230111111, when, lat=59 + when / 100_000, sog=10.5)
    # Another ship's newer report does not move this ship's window.
    await save(admin, 276222222, 9000)

    track = await store.track(230111111, minutes=5, limit=100)
    assert [position["time"] for position in track] == [4300, 4590, 4600]
    assert track[-1] == {
        "time": 4600,
        "lat": 59.046,
        "lon": 24.7,
        "sog": 10.5,
        "cog": None,
        "heading": None,
    }

    assert len(await store.track(230111111, minutes=60, limit=100)) == 5


async def test_track_keeps_the_newest_when_there_are_too_many(admin, store):
    for when in range(1000, 1100, 10):
        await save(admin, 230111111, when)

    track = await store.track(230111111, minutes=60, limit=3)
    assert [position["time"] for position in track] == [1070, 1080, 1090]


async def test_track_of_a_ship_nobody_saw_is_empty(admin, store):
    await save(admin, 230111111, 1000)
    assert await store.track(999999999, minutes=60, limit=100) == []


async def test_a_database_without_trackers_tables_has_no_ships(admin, store):
    await save(admin, 230111111, 1000)
    assert len(await store.latest()) == 1
    assert len(await store.track(230111111, 60, 100)) == 1

    # Gone, with the queries already prepared on the connections that are open.
    await admin.execute("DROP TABLE positions, ship_counts")
    assert await store.latest() == []
    assert await store.latest() == []
    assert await store.track(230111111, 60, 100) == []

    # And back, as after tracker's first deploy.
    await admin.execute(TABLES)
    await save(admin, 230111111, 2000)
    assert [ship["time"] for ship in await store.latest()] == [2000]
    assert len(await store.track(230111111, 60, 100)) == 1


async def test_a_connection_that_died_is_replaced(admin, store):
    await save(admin, 230111111, 1000)
    await store.latest()
    await store.track(230111111, 60, 100)

    # What a failover does to watch's open connections.
    closed = await admin.fetchval(
        "SELECT count(*) FROM (SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
        "WHERE datname = current_database() AND pid <> pg_backend_pid()) AS others"
    )
    assert closed >= 2

    assert len(await store.latest()) == 1
    assert len(await store.track(230111111, 60, 100)) == 1


async def test_reads_do_not_pile_up_behind_a_slow_database(admin):
    database = Database(URL, size=1, timeout=0.5)
    try:
        slow = asyncio.create_task(database.fetch("SELECT pg_sleep(5)"))
        await asyncio.sleep(0.05)
        started = time.monotonic()
        with pytest.raises(Unavailable, match="busy"):
            await database.fetch("SELECT 1")
        assert time.monotonic() - started < 2
        with pytest.raises(Unavailable):
            await slow

        [row] = await database.fetch("SELECT 1 AS one")
        assert row["one"] == 1
    finally:
        await database.close()


async def test_watch_needs_no_more_than_the_right_to_read(admin):
    # The cluster gives watch a role that is only a member of pg_read_all_data (infra #22).
    await save(admin, 230111111, 1000)
    await admin.execute("DROP ROLE IF EXISTS watch_test")
    await admin.execute(
        "CREATE ROLE watch_test LOGIN PASSWORD 'watch_test' IN ROLE pg_read_all_data"
    )
    parts = urllib.parse.urlsplit(URL)
    port = f":{parts.port}" if parts.port else ""
    reader = parts._replace(netloc=f"watch_test:watch_test@{parts.hostname}{port}")
    store = PostgresStore(urllib.parse.urlunsplit(reader), track_connections=1, timeout=5)
    try:
        assert len(await store.latest()) == 1
        assert len(await store.track(230111111, 60, 100)) == 1
    finally:
        await store.close()
        await admin.execute("DROP ROLE watch_test")


async def test_a_database_that_is_not_there_is_unavailable_and_not_a_long_wait():
    # Needs no database: nothing listens on port 1.
    nowhere = "postgresql://watch:watch@127.0.0.1:1/watch"
    store = PostgresStore(nowhere, track_connections=1, timeout=0.5)
    started = time.monotonic()
    with pytest.raises(Unavailable):
        await store.latest()
    with pytest.raises(Unavailable):
        await store.track(230111111, 60, 100)
    assert time.monotonic() - started < 5
    await store.close()
