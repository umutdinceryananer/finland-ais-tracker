import asyncio
import json

import httpx
import pytest

from loadgen.live import (
    Stats,
    Waiting,
    deliver,
    read_last_accepted,
    to_report,
    write_metrics,
)
from loadgen.replay import SetupError

LOCATION = {"time": 1796601600, "sog": 10.2, "cog": 92.5, "navStat": 0, "rot": 0, "posAcc": True,
            "raim": False, "heading": 93, "lon": 24.75, "lat": 59.5}


def test_a_location_message_becomes_a_live_report_with_the_mmsi_from_the_topic():
    body = to_report("vessels-v2/230111111/location", json.dumps(LOCATION).encode())
    assert body == {**LOCATION, "mmsi": 230111111, "source": "live"}


@pytest.mark.parametrize(
    "topic, payload",
    [
        ("vessels-v2/230111111/metadata", json.dumps(LOCATION).encode()),
        ("vessels-v2/status", b"{}"),
        ("vessels-v2/notanumber/location", json.dumps(LOCATION).encode()),
        ("vessels-v2/230111111/location", b"{not json"),
        ("vessels-v2/230111111/location", b"[1, 2]"),
    ],
)
def test_anything_else_is_not_a_report(topic, payload):
    assert to_report(topic, payload) is None


def test_the_oldest_report_is_left_when_too_many_wait():
    async def go():
        stats = Stats()
        waiting = Waiting(2, stats)
        for n in range(3):
            waiting.put({"n": n})
        return stats, [waiting.queue.get_nowait()["n"] for _ in range(2)]

    stats, left = asyncio.run(go())
    assert left == [1, 2]
    assert stats.dropped == 1


def send_one(handler, give_up=60.0, clock=None):
    stats = Stats()
    stats.last_accepted = 0

    async def go():
        async with httpx.AsyncClient(base_url="http://ingest", transport=httpx.MockTransport(handler)) as client:
            options = {"clock": clock} if clock else {}
            await deliver(client, {"mmsi": 230111111}, stats, give_up, first_backoff=0.001, **options)

    asyncio.run(go())
    return stats


def test_an_accepted_report_is_counted_and_dated():
    stats = send_one(lambda request: httpx.Response(202))
    assert (stats.accepted, stats.retries) == (1, 0)
    assert stats.last_accepted > 0


def test_a_report_is_sent_again_until_ingest_takes_it():
    answers = iter([503, 503, 202])
    stats = send_one(lambda request: httpx.Response(next(answers)))
    assert (stats.accepted, stats.retries) == (1, 2)


def test_a_wrong_report_is_not_sent_again():
    stats = send_one(lambda request: httpx.Response(422))
    assert (stats.accepted, stats.rejected, stats.retries) == (0, 1, 0)


def test_a_report_is_left_after_give_up_seconds():
    now = [0.0]

    def clock():
        now[0] += 1.0  # every look at the clock is one second later
        return now[0]

    stats = send_one(lambda request: httpx.Response(503), give_up=5, clock=clock)
    assert stats.accepted == 0
    assert stats.given_up == 1
    assert stats.last_accepted == 0


def test_a_wrong_address_stops_the_bridge():
    with pytest.raises(SetupError):
        send_one(lambda request: httpx.Response(404))


def test_the_metrics_file_is_written_and_read_back(tmp_path):
    path = str(tmp_path / "live_bridge_staging.prom")
    stats = Stats(received=5, accepted=4, rejected=1, connected=True, last_accepted=1796601600.4)
    write_metrics(path, "staging", stats)
    text = open(path, encoding="utf-8").read()
    assert 'live_bridge_last_accepted_timestamp_seconds{namespace="staging"} 1796601600\n' in text
    assert 'live_bridge_connected{namespace="staging"} 1\n' in text
    assert 'live_bridge_reports_total{namespace="staging",result="accepted"} 4\n' in text
    assert read_last_accepted(path) == 1796601600
    assert read_last_accepted(str(tmp_path / "missing.prom")) is None
