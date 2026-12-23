import asyncio
import logging

import aio_pika
from aio_pika import DeliveryMode, ExchangeType, Message
from yarl import URL

log = logging.getLogger("ingest.broker")

# A machine that dies does not close its connections, so a silent RabbitMQ is the only sign.
# ingest and RabbitMQ send each other a heartbeat, and ingest gives a connection up after
# (HEARTBEAT + 1) * 3 seconds without one: after 18 s. With the library's 60 it was 183 s
# (infra #38). RabbitMQ advises against less than 5.
HEARTBEAT = 5
# How long ingest waits before it tries again to connect. The library's default is 5.
RECONNECT = 1
# The heartbeat is the last resort. A report that gets no confirm within confirm_timeout already
# makes ingest give the connection up, so that the next report goes over a new one, most likely to
# a RabbitMQ that is still there: after about 5 s instead of 18 when a machine dies (infra #38).


class PublishError(Exception):
    """The broker did not confirm the report."""


class Publisher:
    """Publishes to RabbitMQ and returns only after the broker confirms.

    The connection is opened on first use, so the service starts even when
    RabbitMQ is down and answers 503 until the broker is back.
    """

    def __init__(
        self,
        url: str,
        exchange: str = "ais.reports",
        queue: str = "ais.reports",
        routing_key: str = "report",
        confirm_timeout: float = 5.0,
    ) -> None:
        # In the address, because the library takes the heartbeat only from there.
        self._url = URL(url).update_query(heartbeat=HEARTBEAT, reconnect_interval=RECONNECT)
        self._exchange_name = exchange
        self._queue_name = queue
        self._routing_key = routing_key
        self._timeout = confirm_timeout
        self._lock = asyncio.Lock()
        self._connection = None
        self._exchange = None
        # Connections that were given up and are being closed in the background.
        self._closing = set()

    async def _ensure(self):
        if self._exchange is not None:
            return self._exchange
        async with self._lock:
            if self._exchange is not None:
                return self._exchange
            connection = await aio_pika.connect_robust(self._url, timeout=self._timeout)
            try:
                # A RabbitMQ that takes the connection and then does not answer must not keep
                # every report waiting behind this lock.
                async with asyncio.timeout(self._timeout):
                    channel = await connection.channel(publisher_confirms=True)
                    exchange = await channel.declare_exchange(
                        self._exchange_name, ExchangeType.DIRECT, durable=True
                    )
                    queue = await channel.declare_queue(
                        self._queue_name,
                        durable=True,
                        arguments={"x-queue-type": "quorum"},
                    )
                    await queue.bind(exchange, self._routing_key)
            except BaseException:
                await connection.close()
                raise
            self._connection = connection
            self._exchange = exchange
            log.info("connected to RabbitMQ, queue %s", self._queue_name)
            return exchange

    def _give_up(self, exchange) -> None:
        """Forgets the connection that exchange belongs to and closes it in the background.

        Many reports wait on the same connection, so many may time out together: only the first
        one gives it up, and only if no new connection has taken its place yet.
        """
        if exchange is None or exchange is not self._exchange:
            return
        connection, self._connection, self._exchange = self._connection, None, None
        log.warning("no confirm within %s s, giving the connection to RabbitMQ up", self._timeout)
        task = asyncio.get_running_loop().create_task(self._close_quietly(connection))
        self._closing.add(task)
        task.add_done_callback(self._closing.discard)

    @staticmethod
    async def _close_quietly(connection) -> None:
        try:
            await connection.close()
        except Exception as exc:  # noqa: BLE001 - it was given up, whatever goes wrong now
            log.info("closing a connection that was given up: %r", exc)

    async def publish(self, body: bytes, message_id: str, request_id: str | None = None) -> None:
        exchange = None
        try:
            exchange = await self._ensure()
            message = Message(
                body,
                content_type="application/json",
                delivery_mode=DeliveryMode.PERSISTENT,
                message_id=message_id,
                # tracker logs the sender's id when it saves the report (infra #37).
                headers={"x-request-id": request_id} if request_id else None,
            )
            # With confirms on, this returns only after the broker acks.
            # mandatory=True turns an unroutable message into an error.
            await exchange.publish(
                message,
                routing_key=self._routing_key,
                mandatory=True,
                timeout=self._timeout,
            )
        except (
            asyncio.TimeoutError,
            OSError,
            aio_pika.exceptions.AMQPException,
            aio_pika.exceptions.ChannelInvalidStateError,
        ) as exc:
            log.warning("publish failed: %r", exc)
            if isinstance(exc, TimeoutError):
                self._give_up(exchange)
            raise PublishError(str(exc) or exc.__class__.__name__) from exc
        except asyncio.CancelledError as exc:
            # When the library gives a silent connection up, it cancels the reports that still
            # wait for their confirm. They have to end in a 503 too, so that the sender tries
            # again. A cancel of the request itself goes on as it is.
            if asyncio.current_task().cancelling():
                raise
            log.warning("publish failed: the connection to RabbitMQ was given up")
            raise PublishError("the connection to RabbitMQ was given up") from exc

    async def close(self) -> None:
        if self._connection is not None:
            await self._connection.close()
            self._connection = None
            self._exchange = None
