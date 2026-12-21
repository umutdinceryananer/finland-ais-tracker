"""Sends the live Digitraffic AIS feed to ingest (infra docs/decisions.md, Data sources).

`loadgen live --url <ingest> --name <namespace>` subscribes to Digitraffic's
`vessels-v2/+/location` over MQTT on WebSockets, the way `poc/ais-probe` in the infra repo recorded
the feed on 5 November, and posts each message to ingest's `POST /v1/reports`. It sends the message
as it came, plus the `mmsi` from the topic and `"source": "live"`: the shape that the replay sends
with `"source": "recording"`.

A report without a 2xx answer is sent again with the same body, as in the replay, but for
`--give-up` seconds only: the feed does not wait, so a report that ingest cannot take for that long
is counted and left. While ingest does not keep up, at most `--max-waiting` reports wait, and the
oldest one is left for each new one.

Every 15 s it writes to `--metrics` when ingest last accepted a report, for node_exporter's textfile
collector on the bastion. The alert LiveFeedStopped in infra `bastion/monitoring/alerts.yml` fires
when that is more than 5 minutes ago, also when the bridge itself has stopped.
"""

import argparse
import asyncio
import json
import os
import signal
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx
import paho.mqtt.client as mqtt

from loadgen.replay import SetupError, classify, positive

# paho-mqtt 2.2.0 sends the WebSocket PONG frame unmasked. RFC 6455 requires every frame from the
# client to be masked, and Digitraffic closed the connection for it when it sent a ping every 20 s.
# The same fix kept poc/ais-probe connected for the 13 hours of the recording.
_create_frame = mqtt._WebsocketWrapper._create_frame


def _masked_frame(self, opcode, data, do_masking=1):
    return _create_frame(self, opcode, data, 1)


mqtt._WebsocketWrapper._create_frame = _masked_frame

TOPIC = "vessels-v2/+/location"
# Digitraffic asks every client for the name of its app, and no personal details.
USER_HEADER = "iti8801-rebased-live-bridge/1.0"


def to_report(topic: str, payload: bytes) -> dict | None:
    """The body for ingest, or None for a message that is not a position report or cannot be read."""
    segments = topic.split("/")
    if len(segments) != 3 or segments[0] != "vessels-v2" or segments[2] != "location":
        return None
    try:
        body = json.loads(payload)
        if not isinstance(body, dict):
            return None
        body["mmsi"] = int(segments[1])
    except (ValueError, TypeError):
        return None
    body["source"] = "live"
    return body


@dataclass
class Stats:
    received: int = 0  # position reports from the feed
    unreadable: int = 0  # messages on the topic that are not a report
    accepted: int = 0
    rejected: int = 0  # ingest said the report itself is wrong: 400, 413 or 422
    retries: int = 0
    given_up: int = 0  # not accepted within --give-up seconds
    dropped: int = 0  # left while --max-waiting reports were waiting already
    connected: bool = False
    last_accepted: float = field(default_factory=time.time)


class Waiting:
    """The reports that wait for a sender. When full, the oldest one is left for the new one."""

    def __init__(self, size: int, stats: Stats):
        self.queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=size)
        self.stats = stats

    def put(self, body: dict) -> None:
        if self.queue.full():
            self.queue.get_nowait()
            self.queue.task_done()
            self.stats.dropped += 1
        self.queue.put_nowait(body)


async def deliver(
    client: httpx.AsyncClient,
    body: dict,
    stats: Stats,
    give_up: float,
    first_backoff: float = 0.5,
    max_backoff: float = 10.0,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    deadline = clock() + give_up
    backoff = first_backoff
    attempts = 0
    while True:
        attempts += 1
        if attempts > 1:
            stats.retries += 1
        try:
            answer = await client.post("/v1/reports", json=body)
        except httpx.HTTPError:
            pass  # no answer, for example while the app address moves: send it again
        else:
            verdict = classify(answer.status_code)
            if verdict == "accepted":
                stats.accepted += 1
                stats.last_accepted = time.time()
                return
            if verdict == "rejected":
                stats.rejected += 1
                return
            if verdict == "setup" and stats.accepted == 0:
                raise SetupError(f"{answer.request.url} answered {answer.status_code}: is the address wrong?")
        if clock() + backoff > deadline:
            stats.given_up += 1
            return
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, max_backoff)


async def sender(client: httpx.AsyncClient, waiting: Waiting, stats: Stats, give_up: float) -> None:
    while True:
        body = await waiting.queue.get()
        try:
            await deliver(client, body, stats, give_up)
        finally:
            waiting.queue.task_done()


METRIC = "live_bridge_last_accepted_timestamp_seconds"


def read_last_accepted(path: str) -> float | None:
    """The last acceptance that an earlier run wrote, so that a bridge that keeps crashing and
    restarting does not look as if it had just accepted a report."""
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.startswith(METRIC):
                    return float(line.split()[-1])
    except (OSError, ValueError):
        return None
    return None


def write_metrics(path: str, name: str, stats: Stats) -> None:
    labels = f'{{namespace="{name}"}}'
    lines = [
        f"# HELP {METRIC} When ingest last accepted a report of the live feed.",
        f"# TYPE {METRIC} gauge",
        f"{METRIC}{labels} {stats.last_accepted:.0f}",
        "# HELP live_bridge_connected 1 while the bridge is connected to Digitraffic.",
        "# TYPE live_bridge_connected gauge",
        f"live_bridge_connected{labels} {int(stats.connected)}",
        "# HELP live_bridge_reports_total Reports of the live feed, by what became of them.",
        "# TYPE live_bridge_reports_total counter",
    ]
    for result in ("received", "accepted", "rejected", "given_up", "dropped"):
        lines.append(f'live_bridge_reports_total{{namespace="{name}",result="{result}"}} {getattr(stats, result)}')
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(temporary, path)


def connect(host: str, port: int, tls: bool, on_report: Callable[[dict], None], stats: Stats) -> mqtt.Client:
    """Connects to Digitraffic in paho's own thread, which calls on_report for each report and
    reconnects by itself."""

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            print(f"Digitraffic refused the connection: {reason_code}", flush=True)
            return
        stats.connected = True
        print(f"Connected to {host}, subscribing to {TOPIC}", flush=True)
        client.subscribe(TOPIC)

    def on_disconnect(client, userdata, flags, reason_code, properties):
        stats.connected = False
        print(f"Connection to {host} closed: {reason_code}", flush=True)

    def on_message(client, userdata, message):
        body = to_report(message.topic, message.payload)
        if body is None:
            stats.unreadable += 1
        else:
            on_report(body)

    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=f"iti8801-rebased-{uuid.uuid4()}",
        transport="websockets",
    )
    client.ws_set_options(path="/mqtt", headers={"Digitraffic-User": USER_HEADER})
    if tls:
        client.tls_set()
    client.reconnect_delay_set(min_delay=2, max_delay=120)
    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message
    client.connect_async(host, port, keepalive=60)
    client.loop_start()
    return client


async def report_loop(args: argparse.Namespace, stats: Stats, waiting: Waiting, every: float = 15) -> None:
    """Writes the metrics every 15 s, and prints a line every 4th time, once a minute."""
    rounds = 0
    while True:
        if args.metrics:
            try:
                write_metrics(args.metrics, args.name, stats)
            except OSError as error:
                print(f"Cannot write {args.metrics}: {error}", flush=True)
        if rounds % 4 == 0:
            print(
                f"{'connected' if stats.connected else 'NOT connected'}  received {stats.received}  "
                f"accepted {stats.accepted}  rejected {stats.rejected}  retries {stats.retries}  "
                f"given up {stats.given_up}  dropped {stats.dropped}  waiting {waiting.queue.qsize()}  "
                f"last accepted {time.time() - stats.last_accepted:.0f} s ago",
                flush=True,
            )
        rounds += 1
        await asyncio.sleep(every)


async def run(args: argparse.Namespace, stats: Stats) -> None:
    loop = asyncio.get_running_loop()
    waiting = Waiting(args.max_waiting, stats)
    stop = asyncio.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(signum, stop.set)
        except (NotImplementedError, RuntimeError):  # Windows, or not the main thread
            pass

    def on_report(body: dict) -> None:
        # Called in paho's thread: hand the report over to the event loop.
        loop.call_soon_threadsafe(_arrived, body)

    def _arrived(body: dict) -> None:
        stats.received += 1
        waiting.put(body)

    limits = httpx.Limits(max_connections=args.senders, max_keepalive_connections=args.senders)
    async with httpx.AsyncClient(base_url=args.url, timeout=args.timeout, limits=limits) as client:
        try:
            health = await client.get("/healthz")
        except httpx.HTTPError as exc:
            raise SystemExit(f"{args.url}/healthz did not answer ({exc.__class__.__name__}), not starting")
        if not health.is_success:
            raise SystemExit(f"{args.url}/healthz answered {health.status_code}, not starting")

        print(f"Sending the live feed from {args.host} to {args.url} as {args.name}", flush=True)
        mqtt_client = connect(args.host, args.port, not args.no_tls, on_report, stats)
        tasks = [asyncio.create_task(sender(client, waiting, stats, args.give_up)) for _ in range(args.senders)]
        tasks.append(asyncio.create_task(report_loop(args, stats, waiting)))
        stopping = asyncio.create_task(stop.wait())
        try:
            done, _ = await asyncio.wait([stopping, *tasks], return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if task is not stopping:
                    task.result()  # a sender that stopped with SetupError ends the bridge
        finally:
            mqtt_client.loop_stop()
            mqtt_client.disconnect()
            for task in tasks:
                task.cancel()
            stopping.cancel()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="loadgen live", description=__doc__.split("\n")[0])
    parser.add_argument("--url", required=True, help="where ingest answers, for example https://staging.ships.yananer.dev:8443")
    parser.add_argument("--name", required=True, help="the namespace it sends to, staging or production, for the metrics")
    parser.add_argument("--metrics", help="file for node_exporter's textfile collector; none if left out")
    parser.add_argument("--host", default="meri.digitraffic.fi", help="(default: %(default)s)")
    parser.add_argument("--port", type=int, default=443, help="(default: %(default)s)")
    parser.add_argument("--no-tls", action="store_true", help="for a local test broker only")
    parser.add_argument("--senders", type=positive(int), default=20, help="reports sent at once (default: %(default)s)")
    parser.add_argument(
        "--max-waiting", type=positive(int), default=10_000, help="reports that may wait for a sender (default: %(default)s)"
    )
    parser.add_argument(
        "--give-up", type=positive(float), default=300, help="seconds to keep sending a report again (default: %(default)s)"
    )
    parser.add_argument("--timeout", type=positive(float), default=10, help="seconds to wait for one answer (default: %(default)s)")
    args = parser.parse_args(argv)

    stats = Stats()
    if args.metrics:
        earlier = read_last_accepted(args.metrics)
        if earlier is not None:
            stats.last_accepted = earlier
    try:
        asyncio.run(run(args, stats))
    except KeyboardInterrupt:
        pass
    except SetupError as error:
        parser.exit(2, f"Stopped: {error}\n")
    else:
        # Stopped on purpose, by systemctl stop or Ctrl+C: take the metrics away, so that no alert
        # fires for a bridge that nobody wants to run. After a crash they stay, and age.
        if args.metrics:
            try:
                os.remove(args.metrics)
            except FileNotFoundError:
                pass
    print(
        f"Received {stats.received}, accepted {stats.accepted}, rejected {stats.rejected}, retries {stats.retries}, "
        f"given up {stats.given_up}, dropped {stats.dropped}, unreadable {stats.unreadable}",
        flush=True,
    )
