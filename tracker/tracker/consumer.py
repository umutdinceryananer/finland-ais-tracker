"""Reads `ais.reports` and acknowledges a message only after the commit."""

import asyncio
import contextlib
import logging
import re
import signal
import time
from pathlib import Path

import aio_pika
import asyncpg
from aio_pika import ExchangeType
from yarl import URL

from .config import (
    COMMAND_TIMEOUT,
    CONNECT_TIMEOUT,
    DB_IDLE_SECONDS,
    EXCHANGE,
    HEARTBEAT,
    QUEUE,
    RECONNECT,
    ROUTING_KEY,
    database_url,
    log_level,
    metrics_port,
    migrate_on_start,
    pool_size,
    prefetch,
    rabbitmq_url,
    ready_file,
    retry_seconds,
)
from .metrics import Metrics
from .store import InvalidReport, migrate, parse_report, save_report

log = logging.getLogger("tracker")

# ingest puts the sender's X-Request-Id into the message, and tracker logs it with the report, so
# that one report can be followed through both in Loki (infra #37). Checked again here, because
# anybody who may publish to the queue could put a message there.
REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


def request_id(message: aio_pika.IncomingMessage) -> str | None:
    """The sender's id, or None when the message has none, or none that may go into the log."""
    value = (getattr(message, "headers", None) or {}).get("x-request-id")
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    return value if isinstance(value, str) and REQUEST_ID.fullmatch(value) else None


async def connect_queue() -> aio_pika.abc.AbstractRobustConnection:
    """Connects to RabbitMQ, and again whenever the connection drops.

    Without a timeout a RabbitMQ that takes the connection and then does not answer keeps
    tracker waiting without end. With one, the first connection fails and tracker stops.
    That needs Python 3.11 or newer, where TimeoutError is an OSError, because aio_pika stops
    only on errors that it knows and tries again after any other. The image has 3.13.
    """
    # In the address, because the library takes the heartbeat only from there.
    url = URL(rabbitmq_url()).update_query(heartbeat=HEARTBEAT, reconnect_interval=RECONNECT)
    return await aio_pika.connect_robust(url, timeout=CONNECT_TIMEOUT)


async def declare(channel: aio_pika.Channel):
    """Declares the same exchange and quorum queue as ingest."""
    exchange = await channel.declare_exchange(EXCHANGE, ExchangeType.DIRECT, durable=True)
    queue = await channel.declare_queue(
        QUEUE,
        durable=True,
        arguments={"x-queue-type": "quorum"},
    )
    await queue.bind(exchange, routing_key=ROUTING_KEY)
    return exchange, queue


async def handle_message(
    pool: asyncpg.Pool, message: aio_pika.IncomingMessage, metrics: Metrics
) -> None:
    try:
        report = parse_report(message.body)
    except InvalidReport as exc:
        log.warning("dropping invalid report: %s", exc)
        metrics.reports.labels(result="invalid").inc()
        await message.ack()
        return

    started = time.perf_counter()
    try:
        async with pool.acquire() as conn:
            inserted = await save_report(conn, report)
    except Exception as exc:
        metrics.save_duration.observe(time.perf_counter() - started)
        metrics.reports.labels(result="requeued").inc()
        log.warning("database write failed, the message goes back on the queue: %r", exc)
        if rid := request_id(message):
            log.warning("request %s: report %s:%s goes back on the queue", rid, report["mmsi"], report["time"])
        await asyncio.sleep(retry_seconds())
        await message.nack(requeue=True)
        return

    metrics.save_duration.observe(time.perf_counter() - started)
    # The transaction has committed. A second delivery hits the primary key
    # and does not increment the counter.
    metrics.reports.labels(result="saved" if inserted else "duplicate").inc()
    await message.ack()
    if rid := request_id(message):
        log.info(
            "request %s: report %s:%s %s",
            rid,
            report["mmsi"],
            report["time"],
            "saved" if inserted else "was there already, not saved again",
        )
    if inserted:
        log.debug("saved mmsi=%s time=%s", report["mmsi"], report["time"])
    else:
        log.debug("duplicate mmsi=%s time=%s", report["mmsi"], report["time"])


async def keep_fresh(path: Path) -> None:
    """Touches the ready file every 10 s. A tracker that hangs stops doing it.

    The liveness probe restarts a pod whose file is older than a minute
    (deploy/base/deployment.yaml).
    """
    while True:
        await asyncio.sleep(10)
        path.touch()


async def _wait_for_stop() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()

    def request_stop() -> None:
        loop.call_soon_threadsafe(stop.set)

    try:
        loop.add_signal_handler(signal.SIGINT, stop.set)
        loop.add_signal_handler(signal.SIGTERM, stop.set)
    except NotImplementedError:
        signal.signal(signal.SIGINT, lambda *_: request_stop())
        if hasattr(signal, "SIGTERM"):
            signal.signal(signal.SIGTERM, lambda *_: request_stop())
    await stop.wait()


async def main() -> None:
    logging.basicConfig(
        level=log_level(),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    metrics = Metrics()
    port = metrics_port()
    if port:
        # 0.0.0.0, so the agent can read this port on the pod. On a laptop, localhost reaches it.
        metrics.serve("0.0.0.0", port)
        log.info("serving metrics on port %s", port)
    ready_path = ready_file()
    ready = Path(ready_path) if ready_path else None
    if ready is not None:
        # Left by a run before this one in the same pod, it would say that this one works.
        ready.unlink(missing_ok=True)
    fresh = None
    pool = None
    connection = None
    try:
        # One connection at the start, so that tracker stops when PostgreSQL does not answer.
        # With min_size=1 the pool would keep its last one open without end.
        pool = await asyncpg.create_pool(
            database_url(),
            init_size=1,
            min_size=0,
            max_size=pool_size(),
            max_inactive_connection_lifetime=DB_IDLE_SECONDS,
            timeout=CONNECT_TIMEOUT,
            command_timeout=COMMAND_TIMEOUT,
        )
        connection = await connect_queue()
        # In the cluster a Job has applied the migrations before this pod started.
        if migrate_on_start():
            async with pool.acquire() as conn:
                applied = await migrate(conn)
            if applied:
                log.info("applied %s", ", ".join(applied))
        channel = await connection.channel()
        await channel.set_qos(prefetch_count=prefetch())
        _, queue = await declare(channel)

        async def on_message(message: aio_pika.IncomingMessage) -> None:
            await handle_message(pool, message, metrics)

        await queue.consume(on_message)
        log.info("reading queue %s", queue.name)
        if ready is not None:
            ready.touch()
            fresh = asyncio.create_task(keep_fresh(ready))
        await _wait_for_stop()
    finally:
        if fresh is not None:
            fresh.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await fresh
        if ready is not None:
            ready.unlink(missing_ok=True)
        if connection is not None:
            await connection.close()
        if pool is not None:
            await pool.close()
