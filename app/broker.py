import asyncio
import logging

import aio_pika
from aio_pika import DeliveryMode, ExchangeType, Message

log = logging.getLogger("ingest.broker")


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
        self._url = url
        self._exchange_name = exchange
        self._queue_name = queue
        self._routing_key = routing_key
        self._timeout = confirm_timeout
        self._lock = asyncio.Lock()
        self._connection = None
        self._exchange = None

    async def _ensure(self):
        if self._exchange is not None:
            return self._exchange
        async with self._lock:
            if self._exchange is not None:
                return self._exchange
            connection = await aio_pika.connect_robust(self._url, timeout=self._timeout)
            try:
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

    async def publish(self, body: bytes, message_id: str) -> None:
        try:
            exchange = await self._ensure()
            message = Message(
                body,
                content_type="application/json",
                delivery_mode=DeliveryMode.PERSISTENT,
                message_id=message_id,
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
            raise PublishError(str(exc) or exc.__class__.__name__) from exc

    async def close(self) -> None:
        if self._connection is not None:
            await self._connection.close()
            self._connection = None
            self._exchange = None
