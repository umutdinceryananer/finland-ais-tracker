#!/usr/bin/env python3
"""Measures and records the Digitraffic AIS feed.

A one-off feasibility tool, not project code. It answers these questions:
message rate, number of vessels, share of the Gulf of Finland, whether the feed
has duplicates, and the order and delay of the messages. The recording can be
used later by the load generator.

Usage:
    python ais_probe.py --hours 6

Output goes to the --out folder:
    ais-<start>-<part>.tsv.gz  one line per message: receive_ms, topic, raw JSON (tab separated)
    summary.json               summary of the measurements, updated every minute

Data source: Fintraffic / digitraffic.fi, license CC 4.0 BY
"""

import argparse
import gzip
import json
import random
import signal
import threading
import time
import uuid
from collections import Counter, defaultdict, deque
from pathlib import Path

import paho.mqtt.client as mqtt

# paho-mqtt 2.2.0 sends the WebSocket PONG frame unmasked. RFC 6455 requires every frame
# from the client to be masked, and a server that follows the rule strictly closes the connection.
# In local testing the connection dropped for this reason when the server sent a ping every 20 seconds.
_create_frame = mqtt._WebsocketWrapper._create_frame


def _masked_frame(self, opcode, data, do_masking=1):
    return _create_frame(self, opcode, data, 1)


mqtt._WebsocketWrapper._create_frame = _masked_frame

APP = "iti8801-feasibility"
USER_HEADER = f"{APP}/0.1"  # Digitraffic asks for no personal details, only the app name
TOPIC = "vessels-v2/#"

# Rough bounding box for the Gulf of Finland
GULF = {"lat_min": 59.0, "lat_max": 60.8, "lon_min": 22.0, "lon_max": 30.5}

RECENT_PER_VESSEL = 64  # last reports kept per vessel for the duplicate check
LAG_SAMPLES = 50_000  # number of samples kept for the lag percentiles


def percentile(values, q):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


class Stats:
    """Counts messages. It touches neither files nor the network, so it can be tested on its own."""

    def __init__(self, started):
        self.started = started
        self.kinds = Counter()
        self.payload_bytes = 0
        self.per_minute = Counter()
        self.vessels = set()
        self.vessels_gulf = set()
        self.gulf_reports = 0
        self.last_time = {}
        self.recent = defaultdict(lambda: deque(maxlen=RECENT_PER_VESSEL))
        self.exact_duplicates = 0
        self.same_time_other_position = 0
        self.out_of_order = 0
        self.invalid_position = 0
        self.bad_json = 0
        self.lags = []
        self.lag_seen = 0
        self.last_report = None

    def handle(self, topic, payload, now):
        self.per_minute[int((now - self.started) // 60)] += 1
        self.payload_bytes += len(payload)
        parts = topic.split("/")
        kind = parts[2] if len(parts) == 3 else "other"
        self.kinds[kind] += 1
        if kind in ("location", "locations"):
            self._location(parts[1], payload, now)

    def _location(self, mmsi, payload, now):
        try:
            msg = json.loads(payload)
        except ValueError:
            self.bad_json += 1
            return
        when, lat, lon = msg.get("time"), msg.get("lat"), msg.get("lon")
        if when is None or lat is None or lon is None:
            self.invalid_position += 1
            return
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            self.invalid_position += 1
            return

        self.vessels.add(mmsi)
        self.last_report = (mmsi, lat, lon, msg.get("sog"))
        if (GULF["lat_min"] <= lat <= GULF["lat_max"]
                and GULF["lon_min"] <= lon <= GULF["lon_max"]):
            self.gulf_reports += 1
            self.vessels_gulf.add(mmsi)

        seen = self.recent[mmsi]
        if (when, lat, lon) in seen:
            self.exact_duplicates += 1
        elif any(old_when == when for old_when, _, _ in seen):
            self.same_time_other_position += 1
        seen.append((when, lat, lon))

        if when < self.last_time.get(mmsi, when):
            self.out_of_order += 1
        self.last_time[mmsi] = max(when, self.last_time.get(mmsi, when))

        self._sample_lag(now - when)

    def _sample_lag(self, lag):
        self.lag_seen += 1
        if len(self.lags) < LAG_SAMPLES:
            self.lags.append(lag)
        else:
            slot = random.randrange(self.lag_seen)
            if slot < LAG_SAMPLES:
                self.lags[slot] = lag

    def summary(self, now):
        elapsed = max(now - self.started, 1e-9)
        current_minute = int((now - self.started) // 60)
        full = [v / 60 for m, v in self.per_minute.items() if m < current_minute]
        total = sum(self.kinds.values())
        locations = self.kinds["location"] + self.kinds["locations"]
        return {
            "duration_hours": round(elapsed / 3600, 3),
            "messages_total": total,
            "message_kinds": dict(self.kinds),
            "rate_avg_msg_per_s": round(total / elapsed, 2),
            "rate_minute_p50_msg_per_s": percentile(full, 0.5) and round(percentile(full, 0.5), 2),
            "rate_minute_p95_msg_per_s": percentile(full, 0.95) and round(percentile(full, 0.95), 2),
            "rate_minute_max_msg_per_s": round(max(full), 2) if full else None,
            "vessels": len(self.vessels),
            "vessels_gulf": len(self.vessels_gulf),
            "location_gulf_share": round(self.gulf_reports / locations, 4) if locations else None,
            "avg_message_bytes": round(self.payload_bytes / total, 1) if total else None,
            "exact_duplicates": self.exact_duplicates,
            "same_time_other_position": self.same_time_other_position,
            "out_of_order": self.out_of_order,
            "invalid_position": self.invalid_position,
            "bad_json": self.bad_json,
            "lag_p50_s": percentile(self.lags, 0.5),
            "lag_p95_s": percentile(self.lags, 0.95),
        }


class Recorder:
    """Writes the raw messages into hourly gzip parts, so an interruption does not spoil the whole recording."""

    PART_SECONDS = 3600

    def __init__(self, out_dir, stamp):
        self.out_dir = out_dir
        self.stamp = stamp
        self.part = -1
        self.closed_bytes = 0
        self.raw = None
        self.gz = None
        self.part_started = 0.0

    def _open_next(self, now):
        self._close_part()
        self.part += 1
        self.part_started = now
        path = self.out_dir / f"ais-{self.stamp}-{self.part:03d}.tsv.gz"
        self.raw = open(path, "wb")
        self.gz = gzip.GzipFile(fileobj=self.raw, mode="wb", compresslevel=6)

    def _close_part(self):
        if self.gz is not None:
            self.gz.close()
            self.closed_bytes += self.raw.tell()
            self.raw.close()
            self.gz = None
            self.raw = None

    def write(self, now, topic, payload):
        if self.gz is None or now - self.part_started >= self.PART_SECONDS:
            self._open_next(now)
        text = payload.decode("utf-8", "replace").replace("\t", " ").replace("\n", " ")
        self.gz.write(f"{int(now * 1000)}\t{topic}\t{text}\n".encode("utf-8"))

    def bytes_on_disk(self):
        return self.closed_bytes + (self.raw.tell() if self.raw else 0)

    def close(self):
        self._close_part()


def print_live(stats, lock, last_total):
    """Prints a status line every second, so you can see the tool working on screen."""
    with lock:
        total = sum(stats.kinds.values())
        ships = len(stats.vessels)
        report = stats.last_report
    clock = time.strftime("%H:%M:%S")
    if report:
        mmsi, lat, lon, sog = report
        detail = f"last report {mmsi} {lat:.3f} {lon:.3f} speed {sog} kn"
    else:
        detail = "no position yet"
    print(f"{clock}  {total - last_total:3d} msg/s  total {total}  vessels {ships}  {detail}",
          flush=True)
    return total


def parse_args():
    parser = argparse.ArgumentParser(description="Measures and records the Digitraffic AIS feed")
    parser.add_argument("--live", action="store_true", help="print a status line every second")
    parser.add_argument("--hours", type=float, default=6.0, help="how long to run, in hours")
    parser.add_argument("--out", default="ais-recording", help="output folder")
    parser.add_argument("--max-gb", type=float, default=3.0, help="disk limit for the recording, in GB")
    parser.add_argument("--host", default="meri.digitraffic.fi")
    parser.add_argument("--port", type=int, default=443)
    parser.add_argument("--no-tls", action="store_true", help="for local testing only")
    return parser.parse_args()


def main():
    args = parse_args()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    started = time.time()
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(started))
    stats = Stats(started)
    recorder = Recorder(out_dir, stamp)
    lock = threading.Lock()
    disconnects = [0]
    offline = {"since": None, "total": 0.0}
    stop = threading.Event()
    max_bytes = args.max_gb * 1e9

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            print(f"connection refused: {reason_code}", flush=True)
            return
        if offline["since"] is not None:
            offline["total"] += time.time() - offline["since"]
            offline["since"] = None
        print(f"connected, subscribing to: {TOPIC}", flush=True)
        client.subscribe(TOPIC)

    def on_disconnect(client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:  # do not count our own shutdown
            disconnects[0] += 1
            offline["since"] = time.time()
        print(f"connection closed: {reason_code}", flush=True)

    def on_message(client, userdata, message):
        now = time.time()
        with lock:
            stats.handle(message.topic, message.payload, now)
            recorder.write(now, message.topic, message.payload)

    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=f"{APP}-{uuid.uuid4()}",
        transport="websockets",
    )
    client.ws_set_options(path="/mqtt", headers={"Digitraffic-User": USER_HEADER})
    if not args.no_tls:
        client.tls_set()
    client.reconnect_delay_set(min_delay=2, max_delay=120)
    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message
    client.connect_async(args.host, args.port, keepalive=60)
    client.loop_start()

    summary_path = out_dir / "summary.json"

    def write_summary(now):
        with lock:
            result = stats.summary(now)
            result["recording_mb"] = round(recorder.bytes_on_disk() / 1e6, 1)
        result["disconnects"] = disconnects[0]
        open_gap = now - offline["since"] if offline["since"] is not None else 0.0
        result["offline_s"] = round(offline["total"] + open_gap, 1)
        summary_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        return result

    deadline = started + args.hours * 3600
    next_report = started + 60
    last_total = 0
    while not stop.is_set() and time.time() < deadline:
        stop.wait(1)
        now = time.time()
        if args.live:
            last_total = print_live(stats, lock, last_total)
        if now >= next_report:
            next_report += 60
            r = write_summary(now)
            print(f"{r['duration_hours']:.2f} h, {r['rate_avg_msg_per_s']} msg/s, "
                  f"{r['vessels']} vessels, recording {r['recording_mb']} MB", flush=True)
            if r["messages_total"] == 0:
                print("warning: no messages received yet", flush=True)
            if r["recording_mb"] * 1e6 >= max_bytes:
                print("disk limit reached, stopping", flush=True)
                break

    client.disconnect()
    client.loop_stop()
    with lock:
        recorder.close()
    final = write_summary(time.time())
    print(json.dumps(final, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
