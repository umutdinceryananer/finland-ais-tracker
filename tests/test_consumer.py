"""How tracker starts and stops, without RabbitMQ or PostgreSQL.

These run everywhere, also in the pipeline, which has no RabbitMQ.
"""

import asyncio
import time

import pytest
from aio_pika.exceptions import AMQPError
from pamqp import commands, frame

from tracker import consumer


def test_a_rabbitmq_that_takes_the_connection_and_says_nothing_is_given_up(monkeypatch):
    async def run():
        held = []

        async def silent(reader, writer):
            held.append(writer)  # takes the connection and never answers

        server = await asyncio.start_server(silent, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setenv("RABBITMQ_URL", f"amqp://guest:guest@127.0.0.1:{port}/")
        monkeypatch.setattr(consumer, "CONNECT_TIMEOUT", 0.5)
        started = time.monotonic()
        try:
            with pytest.raises(TimeoutError):
                # The outer limit only keeps a broken test from hanging.
                await asyncio.wait_for(consumer.connect_queue(), 10)
        finally:
            for writer in held:
                writer.close()
            server.close()
        return time.monotonic() - started

    assert asyncio.run(run()) < 5


def test_rabbitmq_is_asked_for_a_short_heartbeat(monkeypatch):
    """The library ignores a heartbeat that is not in the address, and says nothing."""
    asked = []

    async def rabbitmq(reader, writer):
        # Answers only the start of a connection, up to the client's heartbeat.
        async def receive():
            head = await reader.readexactly(7)
            rest = await reader.readexactly(int.from_bytes(head[3:], "big") + 1)
            return frame.unmarshal(head + rest)[2]

        await reader.readexactly(8)  # the protocol header
        writer.write(frame.marshal(commands.Connection.Start(server_properties={}), 0))
        await receive()
        writer.write(frame.marshal(commands.Connection.Tune(2047, 131072, 60), 0))
        asked.append((await receive()).heartbeat)
        writer.close()

    async def run():
        server = await asyncio.start_server(rabbitmq, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setenv("RABBITMQ_URL", f"amqp://guest:guest@127.0.0.1:{port}/production")
        try:
            with pytest.raises(AMQPError):
                await consumer.connect_queue()
        finally:
            server.close()

    asyncio.run(run())

    assert asked == [5]


def test_tracker_says_it_works_only_while_it_reads_the_queue(tmp_path, monkeypatch):
    ready = tmp_path / "ready"
    ready.touch()  # left by a run before this one in the same pod
    monkeypatch.setenv("READY_FILE", str(ready))
    monkeypatch.setenv("MIGRATE_ON_START", "0")
    seen = {}

    class Pool:
        async def close(self):
            pass

    class Queue:
        name = "ais.reports"

        async def consume(self, callback):
            seen["before it reads"] = ready.exists()

    class Channel:
        async def set_qos(self, prefetch_count):
            pass

    class Connection:
        async def channel(self):
            return Channel()

        async def close(self):
            pass

    async def create_pool(*args, **kwargs):
        return Pool()

    async def connect_queue():
        return Connection()

    async def declare(channel):
        return None, Queue()

    async def wait_for_stop():
        seen["while it reads"] = ready.exists()

    monkeypatch.setattr(consumer.asyncpg, "create_pool", create_pool)
    monkeypatch.setattr(consumer, "connect_queue", connect_queue)
    monkeypatch.setattr(consumer, "declare", declare)
    monkeypatch.setattr(consumer, "_wait_for_stop", wait_for_stop)

    asyncio.run(consumer.main())

    assert seen == {"before it reads": False, "while it reads": True}
    assert not ready.exists()  # gone once it stopped


def test_on_a_laptop_no_ready_file_is_written(monkeypatch):
    monkeypatch.delenv("READY_FILE", raising=False)

    assert consumer.ready_file() is None
