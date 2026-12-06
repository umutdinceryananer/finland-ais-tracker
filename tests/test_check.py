"""The check of a run against the database (loadgen/check.py).

The tests of the list need nothing. The tests of the two queries need a PostgreSQL, which they
use through a schema of their own. On a laptop they are skipped without one. In the pipeline a
skip would hide a broken set-up, so there they wait for the database and fail if it never comes.
"""

import asyncio
import os
import time
import uuid

import asyncpg
import pytest

from loadgen import check
from loadgen.recording import Report
from loadgen.replay import Log

# The PostgreSQL of tracker's docker-compose.yml, unless the pipeline says otherwise.
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres:tracker@localhost:5433/postgres")

# tracker's tables, as its migrations/001_positions.sql makes them.
TRACKER_TABLES = """
CREATE TABLE positions (
    mmsi     integer          NOT NULL,
    time     bigint           NOT NULL,
    lat      double precision NOT NULL,
    lon      double precision NOT NULL,
    sog      real,
    cog      real,
    heading  smallint,
    saved_at timestamptz      NOT NULL DEFAULT now(),
    PRIMARY KEY (mmsi, time, lat, lon)
);
CREATE TABLE ship_counts (
    mmsi    integer PRIMARY KEY,
    reports bigint  NOT NULL
);
"""


def report(number, mmsi=230000001, time_=1000, lat=60.0, lon=24.0):
    return Report(number, {"mmsi": mmsi, "time": time_, "lat": lat, "lon": lon})


def write_run(folder, reports) -> str:
    """A run's folder with an accepted.tsv, written the way a replay writes it."""
    log = Log(str(folder))
    for item in reports:
        log.accepted(item, attempts=1)
    log.close()
    return str(folder)


def test_the_list_is_read_by_its_keys_and_a_copy_is_one_key(tmp_path):
    run = write_run(tmp_path / "run", [report(0), report(1, time_=1001), report(2)])

    accepted = check.read_accepted(os.path.join(run, "accepted.tsv"))

    assert accepted.lines == 3
    assert accepted.unreadable == 0
    assert accepted.keys == {(230000001, 1000, 60.0, 24.0), (230000001, 1001, 60.0, 24.0)}


def test_a_position_keeps_every_digit(tmp_path):
    lat, lon = 59.123456789012345, 0.1 + 0.2
    run = write_run(tmp_path / "run", [report(0, lat=lat, lon=lon), report(1, lat=60, lon=24)])

    accepted = check.read_accepted(os.path.join(run, "accepted.tsv"))

    assert accepted.keys == {(230000001, 1000, lat, lon), (230000001, 1000, 60.0, 24.0)}


def test_a_line_that_was_cut_off_is_left_out(tmp_path):
    run = write_run(tmp_path / "run", [report(0)])
    with open(os.path.join(run, "accepted.tsv"), "a", encoding="utf-8") as cut:
        cut.write("230000002\t1000\t60.0")  # the machine stopped in the middle of this line

    accepted = check.read_accepted(os.path.join(run, "accepted.tsv"))

    assert accepted.lines == 1
    assert accepted.unreadable == 1
    assert accepted.keys == {(230000001, 1000, 60.0, 24.0)}


def test_a_file_that_is_not_the_accepted_list_is_refused(tmp_path):
    other = tmp_path / "accepted.tsv"
    other.write_text("number\tstatus\n1\t202\n", encoding="utf-8")

    with pytest.raises(ValueError):
        check.read_accepted(str(other))


def test_the_output_names_the_database_without_its_password():
    named = check.where("postgresql://watch_staging:secret-word@localhost:15432/staging?sslmode=require")

    assert named == "database staging at localhost:15432"
    assert "secret-word" not in named


def test_without_a_database_address_nothing_is_checked(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with pytest.raises(SystemExit) as stopped:
        check.main([write_run(tmp_path / "run", [report(0)])])

    assert stopped.value.code == 2
    assert "DATABASE_URL" in capsys.readouterr().err


def _postgres_up() -> bool:
    async def ping():
        conn = await asyncpg.connect(TEST_DATABASE_URL, timeout=3)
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
    not _postgres_up(), reason="needs a PostgreSQL, for example tracker's docker compose up -d --wait"
)


@pytest.fixture
def database():
    """The address of a schema of its own with tracker's tables, empty. Dropped after the test."""
    name = f"test_{uuid.uuid4().hex[:12]}"
    # asyncpg hands an address parameter that it does not know to PostgreSQL as a setting.
    address = f"{TEST_DATABASE_URL}{'&' if '?' in TEST_DATABASE_URL else '?'}search_path={name}"

    async def execute(where, *statements):
        conn = await asyncpg.connect(where)
        try:
            for statement in statements:
                await conn.execute(statement)
        finally:
            await conn.close()

    asyncio.run(execute(TEST_DATABASE_URL, f"CREATE SCHEMA {name}"))
    asyncio.run(execute(address, TRACKER_TABLES))
    yield address
    asyncio.run(execute(TEST_DATABASE_URL, f"DROP SCHEMA {name} CASCADE"))


async def _save(conn, key, count=True):
    """Saves one report the way tracker does: the row, and the ship's counter with it."""
    await conn.execute("INSERT INTO positions (mmsi, time, lat, lon) VALUES ($1, $2, $3, $4)", *key)
    if count:
        await conn.execute(
            "INSERT INTO ship_counts (mmsi, reports) VALUES ($1, 1) "
            "ON CONFLICT (mmsi) DO UPDATE SET reports = ship_counts.reports + 1",
            key[0],
        )


def _checked(address, keys, saved, wait=0.0, uncounted=(), late=()):
    """Saves `saved`, then checks `keys`. `late` are saved half a second into the check."""

    async def run():
        conn = await asyncpg.connect(address)
        writer = await asyncpg.connect(address)
        said = []
        try:
            for key in saved:
                await _save(conn, key, count=key not in uncounted)

            async def save_late():
                await asyncio.sleep(0.5)
                for key in late:
                    await _save(writer, key)

            saving = asyncio.create_task(save_late()) if late else None
            result = await check.check(conn, set(keys), wait=wait, every=0.2, say=said.append)
            if saving is not None:
                await saving
            return result, said
        finally:
            await conn.close()
            await writer.close()

    return asyncio.run(run())


A = (230000001, 1000, 60.0, 24.0)
B = (230000001, 1001, 60.5, 24.5)
C = (230000002, 1000, 59.123456789012345, 0.1 + 0.2)


@needs_postgres
def test_a_run_that_was_saved_whole_passes(database):
    result, said = _checked(database, [A, B, C], saved=[A, B, C])

    assert result.ok
    assert result.lost == [] and result.counters == []
    assert said == []


@needs_postgres
def test_an_accepted_report_that_is_not_saved_is_lost(database):
    result, _ = _checked(database, [A, B, C], saved=[A, C])

    assert not result.ok
    assert result.lost == [B]
    assert result.counters == []


@needs_postgres
def test_the_same_time_at_another_position_is_a_report_of_its_own(database):
    elsewhere = (A[0], A[1], 61.0, 24.0)

    result, _ = _checked(database, [A, elsewhere], saved=[A])

    assert result.lost == [elsewhere]


@needs_postgres
def test_a_report_that_tracker_saves_a_moment_later_is_waited_for(database):
    result, said = _checked(database, [A, B], saved=[A], late=[B], wait=10.0)

    assert result.ok
    assert said and "1 are not in the database yet" in said[0]


@needs_postgres
def test_a_report_that_was_counted_twice_shows(database):
    async def count_again():
        conn = await asyncpg.connect(database)
        try:
            await conn.execute("UPDATE ship_counts SET reports = reports + 1 WHERE mmsi = $1", A[0])
        finally:
            await conn.close()

    async def run():
        conn = await asyncpg.connect(database)
        try:
            for key in (A, B, C):
                await _save(conn, key)
            await count_again()
            return await check.check(conn, {A, B, C}, wait=0)
        finally:
            await conn.close()

    result = asyncio.run(run())

    assert not result.ok
    assert result.lost == []
    assert result.counters == [(A[0], 3, 2)]


@needs_postgres
def test_a_report_that_was_saved_without_its_count_shows(database):
    result, _ = _checked(database, [A, C], saved=[A, C], uncounted=[C])

    assert result.lost == []
    assert result.counters == [(C[0], None, 1)]


@needs_postgres
def test_the_command_lists_what_is_lost_and_passes_once_it_is_saved(database, tmp_path, capsys):
    run = write_run(tmp_path / "run", [report(0), report(1, time_=1001, lat=60.5, lon=24.5), report(2)])
    lost_list = os.path.join(run, "missing.tsv")

    async def save(*keys):
        conn = await asyncpg.connect(database)
        try:
            for key in keys:
                await _save(conn, key)
        finally:
            await conn.close()

    asyncio.run(save(A))
    with pytest.raises(SystemExit) as stopped:
        check.main([run, "--database-url", database, "--wait", "0"])
    assert stopped.value.code == 1
    with open(lost_list, encoding="utf-8") as listed:
        assert listed.read() == "mmsi\ttime\tlat\tlon\n230000001\t1001\t60.5\t24.5\n"
    output = capsys.readouterr().out
    assert "3 accepted reports, 2 different ones from 1 ships" in output
    assert "LOST: 1 accepted reports are not in the database" in output

    asyncio.run(save(B))
    with pytest.raises(SystemExit) as stopped:
        check.main([run, "--database-url", database, "--wait", "0"])
    assert stopped.value.code == 0
    assert not os.path.exists(lost_list)
    assert "OK: all 2 are in the database" in capsys.readouterr().out


@needs_postgres
def test_the_check_cannot_change_the_database(database):
    async def run():
        conn = await asyncpg.connect(database, server_settings=check.READ_ONLY)
        try:
            with pytest.raises(asyncpg.ReadOnlySQLTransactionError):
                await conn.execute("DELETE FROM positions")
        finally:
            await conn.close()

    asyncio.run(run())
