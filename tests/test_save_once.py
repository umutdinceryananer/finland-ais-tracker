"""The same report is stored once, and the counter moves once."""

import asyncio
import json

import asyncpg
import pytest
from aio_pika import DeliveryMode, Message

from tracker.config import database_url, rabbitmq_url
from tracker.consumer import declare, handle_message, request_id
from tracker.metrics import Metrics
from tracker.store import InvalidReport, migrate, parse_report

SAMPLE = {
    "mmsi": 230123456,
    "time": 1730800000,
    "lat": 59.95,
    "lon": 24.9,
    "sog": 11.2,
    "cog": 90.5,
    "heading": 511,
}


class FakeMessage:
    def __init__(self, body: bytes):
        self.body = body
        self.acked = False
        self.requeued = None

    async def ack(self):
        self.acked = True

    async def nack(self, requeue=True):
        self.requeued = requeue


class BrokenPool:
    def acquire(self):
        return self

    async def __aenter__(self):
        raise asyncpg.PostgresConnectionError("database is down")

    async def __aexit__(self, *exc):
        return False


def test_parse_keeps_the_optional_fields():
    report = parse_report(json.dumps(SAMPLE).encode())
    assert report["mmsi"] == SAMPLE["mmsi"]
    assert report["heading"] == 511
    assert "nav_status" not in report


def test_parse_keeps_a_known_source_and_never_drops_a_report_for_another():
    assert parse_report(json.dumps({**SAMPLE, "source": "live"}).encode())["source"] == "live"
    for source in (None, "satellite", 7, ["live"]):
        report = parse_report(json.dumps({**SAMPLE, "source": source}).encode())
        assert report["mmsi"] == SAMPLE["mmsi"]
        assert "source" not in report


def test_parse_keeps_the_ships_status_and_never_drops_a_report_for_a_wrong_one():
    for status in (0, 1, 5, 15):
        report = parse_report(json.dumps({**SAMPLE, "navStat": status}).encode())
        assert report["nav_status"] == status
    for status in (None, -1, 16, True, 1.5, "1", [1]):
        report = parse_report(json.dumps({**SAMPLE, "navStat": status}).encode())
        assert report["mmsi"] == SAMPLE["mmsi"]
        assert "nav_status" not in report


def test_parse_rejects_a_report_without_a_position():
    with pytest.raises(InvalidReport):
        parse_report(b'{"mmsi": 230123456, "time": 1730800000}')


def test_speed_and_course_use_the_same_ranges_as_ingest():
    too_fast = json.dumps({**SAMPLE, "sog": 1e39}).encode()
    bad_course = json.dumps({**SAMPLE, "cog": 360.1}).encode()
    with pytest.raises(InvalidReport):
        parse_report(too_fast)
    with pytest.raises(InvalidReport):
        parse_report(bad_course)


class Headers:
    def __init__(self, headers):
        self.headers = headers


def test_the_request_id_is_read_only_when_it_may_go_into_the_log():
    assert request_id(Headers({"x-request-id": "demo-1"})) == "demo-1"
    assert request_id(Headers({"x-request-id": b"demo-1"})) == "demo-1"
    for bad in ("demo 1", "demo-1\nforged line", "x" * 65, 7, None):
        assert request_id(Headers({"x-request-id": bad})) is None
    assert request_id(Headers({})) is None
    assert request_id(Headers(None)) is None


def test_invalid_message_is_not_retried():
    message = FakeMessage(b"not json")

    asyncio.run(handle_message(BrokenPool(), message, Metrics()))

    assert message.acked
    assert message.requeued is None


def test_an_unreadable_report_counts_as_invalid():
    message = FakeMessage(b"not json")
    metrics = Metrics()

    asyncio.run(handle_message(BrokenPool(), message, metrics))

    assert metrics.registry.get_sample_value("tracker_reports_total", {"result": "invalid"}) == 1


def test_database_failure_is_not_acknowledged(monkeypatch):
    monkeypatch.setenv("RETRY_SECONDS", "0")
    message = FakeMessage(json.dumps(SAMPLE).encode())

    asyncio.run(handle_message(BrokenPool(), message, Metrics()))

    assert not message.acked
    assert message.requeued is True


def _services_up() -> bool:
    async def ping():
        conn = await asyncpg.connect(database_url(), timeout=3)
        await conn.close()
        from aio_pika import connect_robust

        connection = await connect_robust(rabbitmq_url(), timeout=3)
        await connection.close()

    try:
        asyncio.run(ping())
    except Exception:
        return False
    return True


async def _counts(conn, mmsi):
    positions = await conn.fetchval("SELECT count(*) FROM positions WHERE mmsi = $1", mmsi)
    reports = await conn.fetchval("SELECT reports FROM ship_counts WHERE mmsi = $1", mmsi)
    return positions, reports


async def _publish_and_handle(pool, reports):
    from aio_pika import connect_robust

    connection = await connect_robust(rabbitmq_url())
    try:
        channel = await connection.channel()
        await channel.set_qos(prefetch_count=50)
        exchange, queue = await declare(channel)
        await queue.purge()
        for report in reports:
            await exchange.publish(
                Message(
                    json.dumps(report).encode(),
                    content_type="application/json",
                    delivery_mode=DeliveryMode.PERSISTENT,
                    message_id=f"{report['mmsi']}:{report['time']}",
                ),
                routing_key="report",
            )
        for _ in reports:
            incoming = await queue.get(timeout=5)
            assert incoming is not None
            await handle_message(pool, incoming, Metrics())
    finally:
        await connection.close()


async def _prepare(mmsi):
    pool = await asyncpg.create_pool(database_url(), min_size=1, max_size=2)
    async with pool.acquire() as conn:
        await migrate(conn)
        await conn.execute("DELETE FROM positions WHERE mmsi = $1", mmsi)
        await conn.execute("DELETE FROM ship_counts WHERE mmsi = $1", mmsi)
    return pool


@pytest.mark.skipif(
    not _services_up(),
    reason="start RabbitMQ and PostgreSQL with docker compose up -d --wait",
)
def test_same_report_twice_is_saved_once():
    async def run():
        pool = await _prepare(SAMPLE["mmsi"])
        try:
            await _publish_and_handle(pool, [SAMPLE, SAMPLE])
            async with pool.acquire() as conn:
                positions, reports = await _counts(conn, SAMPLE["mmsi"])
            assert positions == 1
            assert reports == 1
        finally:
            await pool.close()

    asyncio.run(run())


@pytest.mark.skipif(
    not _services_up(),
    reason="start RabbitMQ and PostgreSQL with docker compose up -d --wait",
)
def test_same_time_and_another_position_is_kept():
    """MMSI and time alone are not the key. A second position is a new report."""
    first = {"mmsi": 230123458, "time": 1730800001, "lat": 59.0, "lon": 24.0}
    second = {**first, "lat": 60.0}

    async def run():
        pool = await _prepare(first["mmsi"])
        try:
            await _publish_and_handle(pool, [first, second])
            async with pool.acquire() as conn:
                positions, reports = await _counts(conn, first["mmsi"])
            assert positions == 2
            assert reports == 2
        finally:
            await pool.close()

    asyncio.run(run())
