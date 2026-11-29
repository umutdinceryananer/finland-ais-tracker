import asyncio
import json
import os
import time

import httpx

from loadgen.recording import Report
from loadgen.replay import Log, Stats, replay


def reports(n):
    return [Report(i, {"mmsi": 230000000 + i, "time": 1000 + i, "lat": 60.0, "lon": 24.0}) for i in range(n)]


def run_replay(tmp_path, handler, items, rate=1000.0):
    log = Log(str(tmp_path / "run"))
    stats = Stats()

    async def go():
        async with httpx.AsyncClient(base_url="http://ingest", transport=httpx.MockTransport(handler)) as client:
            await replay(items, client, log, stats, rate=rate, first_backoff=0.001)

    asyncio.run(go())
    log.close()
    return stats


def rows(tmp_path, name):
    with open(os.path.join(tmp_path, "run", name), encoding="utf-8") as f:
        header, *lines = [line.rstrip("\n").split("\t") for line in f]
    return [dict(zip(header, line)) for line in lines]


def test_every_report_is_accepted_and_listed_by_its_key(tmp_path):
    stats = run_replay(tmp_path, lambda request: httpx.Response(202), reports(5))
    assert stats.accepted == 5 and stats.retries == 0
    listed = [(row["mmsi"], row["time"], row["lat"], row["lon"]) for row in rows(tmp_path, "accepted.tsv")]
    assert listed == [tuple(str(value) for value in r.key) for r in reports(5)]


def test_a_report_without_2xx_is_sent_again_with_the_same_body(tmp_path):
    seen = {}

    def handler(request):
        body = json.loads(request.content)
        key = (body["mmsi"], body["time"])
        seen.setdefault(key, []).append(body)
        if len(seen[key]) == 1:
            return httpx.Response(503)
        if len(seen[key]) == 2:
            raise httpx.ConnectError("the app address is moving")
        return httpx.Response(202)

    stats = run_replay(tmp_path, handler, reports(3))
    assert stats.accepted == 3 and stats.retries == 6
    assert all(len(bodies) == 3 and bodies[0] == bodies[2] for bodies in seen.values())
    assert [row["attempts"] for row in rows(tmp_path, "accepted.tsv")] == ["3", "3", "3"]


def test_an_invalid_report_is_not_sent_again(tmp_path):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(422, json={"detail": "lat must be at most 90"})

    stats = run_replay(tmp_path, handler, reports(1))
    assert len(calls) == 1 and stats.rejected == 1 and stats.accepted == 0
    assert rows(tmp_path, "rejected.tsv")[0]["status"] == "422"


def test_keeps_the_stated_rate(tmp_path):
    start = time.monotonic()
    stats = run_replay(tmp_path, lambda request: httpx.Response(202), reports(21), rate=100.0)
    assert stats.accepted == 21
    # 20 intervals of 10 ms. Windows timers can fire one clock tick, about 16 ms, early.
    assert time.monotonic() - start >= 0.18
