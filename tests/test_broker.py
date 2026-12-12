import asyncio

import pytest
from pamqp import commands, frame

from app.broker import PublishError, Publisher


def test_rabbitmq_is_asked_for_a_short_heartbeat():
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
        publisher = Publisher(f"amqp://guest:guest@127.0.0.1:{port}/production")
        try:
            with pytest.raises(PublishError):
                await publisher.publish(b"{}", "230123456:1730800000")
        finally:
            server.close()

    asyncio.run(run())

    assert asked == [5]


def publish_through(exchange):
    publisher = Publisher("amqp://guest:guest@localhost/")
    publisher._exchange = exchange  # as if it were connected
    asyncio.run(publisher.publish(b"{}", "230123456:1730800000"))


def test_a_report_fails_when_its_connection_is_given_up():
    class Exchange:
        async def publish(self, *args, **kwargs):
            raise asyncio.CancelledError  # what the library does to a report that still waits

    with pytest.raises(PublishError):
        publish_through(Exchange())


def test_a_cancelled_request_stays_cancelled():
    class Exchange:
        async def publish(self, *args, **kwargs):
            asyncio.current_task().cancel()  # what uvicorn does when a pod has to stop
            await asyncio.sleep(1)

    with pytest.raises(asyncio.CancelledError):
        publish_through(Exchange())


def test_the_request_id_goes_into_the_message():
    headers = []

    class Exchange:
        async def publish(self, message, **kwargs):
            headers.append(message.headers)

    publisher = Publisher("amqp://guest:guest@localhost/")
    publisher._exchange = Exchange()  # as if it were connected
    asyncio.run(publisher.publish(b"{}", "230123456:1730800000", request_id="demo-1"))
    asyncio.run(publisher.publish(b"{}", "230123456:1730800001"))

    assert headers == [{"x-request-id": "demo-1"}, {}]


class Connection:
    def __init__(self):
        self.closed = 0

    async def close(self):
        self.closed += 1


def test_a_report_without_a_confirm_gives_the_connection_up_once():
    class Exchange:
        async def publish(self, *args, **kwargs):
            raise TimeoutError  # no confirm within the timeout, as from a machine that died

    connection = Connection()

    async def run():
        publisher = Publisher("amqp://guest:guest@localhost/")
        publisher._connection, publisher._exchange = connection, Exchange()  # as if connected
        results = await asyncio.gather(
            *(publisher.publish(b"{}", f"230123456:{n}") for n in range(3)), return_exceptions=True
        )
        for _ in range(3):
            await asyncio.sleep(0)  # the connection is closed in the background
        return publisher, results

    publisher, results = asyncio.run(run())

    assert all(isinstance(result, PublishError) for result in results)
    assert publisher._exchange is None  # so the next report opens a new connection
    assert connection.closed == 1  # once, although three reports timed out on it
