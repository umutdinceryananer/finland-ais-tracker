"""Publishes numbered messages with confirms to a quorum queue while a machine is hard-rebooted,
then reads the queue and checks that every confirmed message is there (issue #21).

Settings come from the environment:
  RABBITMQ_URL   from the Secret rabbitmq of the namespace
  QUEUE          the test queue, deleted at the end (default reboot-test)
  RATE           messages per second (default 50, the stated load)
  DURATION       seconds of publishing (default 300)
  LEADER_HOST    if set, the queue is declared through this RabbitMQ pod first, so its leader is
                 there (RabbitMQ puts a new queue's leader on the node of the declaring client),
                 for example rabbitmq-server-0.rabbitmq-nodes.data.svc. Publishing then goes
                 through the Service, like ingest's

A publish that fails or is not confirmed is sent again with the same number after a new
connection, as ingest's callers do. So a number can arrive twice, but a confirmed number must
never be missing.
"""

import os
import time
import urllib.parse

import pika

URL = os.environ["RABBITMQ_URL"]
QUEUE = os.environ.get("QUEUE", "reboot-test")
RATE = float(os.environ.get("RATE", "50"))
DURATION = float(os.environ.get("DURATION", "300"))
LEADER_HOST = os.environ.get("LEADER_HOST")


def log(*args):
    print(time.strftime("%H:%M:%S"), *args, flush=True)


def connect(url=URL):
    params = pika.URLParameters(url)
    params.heartbeat = 5
    params.socket_timeout = 5
    params.blocked_connection_timeout = 30
    params.connection_attempts = 1
    connection = pika.BlockingConnection(params)
    channel = connection.channel()
    channel.confirm_delivery()
    channel.queue_declare(QUEUE, durable=True, arguments={"x-queue-type": "quorum"})
    return connection, channel


def close(connection):
    try:
        connection.close()
    except Exception:
        pass


if LEADER_HOST:
    parts = urllib.parse.urlsplit(URL)
    netloc = parts.netloc.replace(f"@{parts.hostname}", f"@{LEADER_HOST}")
    connection, channel = connect(urllib.parse.urlunsplit(parts._replace(netloc=netloc)))
    connection.close()
    log(f"declared {QUEUE} through {LEADER_HOST}")

confirmed = set()
connection = channel = None
connects = 0
start = time.monotonic()
last_confirm = start
longest_gap = 0.0
gap_from = None
number = 1
next_report = start + 10
while time.monotonic() - start < DURATION:
    wait = start + (number - 1) / RATE - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    try:
        if channel is None:
            connection, channel = connect()
            connects += 1
            if connects > 1:
                log(f"connected again, {connects - 1} reconnects so far")
        channel.basic_publish(
            "", QUEUE, str(number).encode(),
            pika.BasicProperties(delivery_mode=2, message_id=str(number)), mandatory=True,
        )
    except Exception as exc:
        if gap_from is None:
            gap_from = time.strftime("%H:%M:%S")
            log(f"message {number} not confirmed: {type(exc).__name__} {str(exc)[:150]}")
        close(connection)
        connection = channel = None
        time.sleep(0.5)
        continue
    now = time.monotonic()
    if now - last_confirm > longest_gap:
        longest_gap = now - last_confirm
    if gap_from is not None:
        log(f"confirms again after {now - last_confirm:.1f} s without one (since {gap_from})")
        gap_from = None
    last_confirm = now
    confirmed.add(number)
    number += 1
    if now >= next_report:
        log(f"{len(confirmed)} confirmed")
        next_report += 10

log(f"published for {DURATION:.0f} s: {len(confirmed)} confirmed, {connects - 1} reconnects, "
    f"longest time without a confirm {longest_gap:.1f} s")

close(connection)
while True:
    try:
        connection, channel = connect()
        break
    except Exception as exc:
        log(f"cannot connect to read the queue yet: {type(exc).__name__}")
        time.sleep(2)

received = []
channel.basic_qos(prefetch_count=1000)
for method, properties, body in channel.consume(QUEUE, inactivity_timeout=10):
    if method is None:
        break
    received.append(int(body))
    channel.basic_ack(method.delivery_tag)
channel.cancel()

unique = set(received)
missing = sorted(confirmed - unique)
log(f"RESULT confirmed {len(confirmed)}, read {len(received)}, duplicates {len(received) - len(unique)}, "
    f"missing {len(missing)}{' ' + str(missing[:20]) if missing else ''}, "
    f"longest time without a confirm {longest_gap:.1f} s")
channel.queue_delete(QUEUE)
close(connection)
