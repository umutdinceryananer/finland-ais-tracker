import asyncio
import random

import httpx

from loadgen.reads import ReadStats, RecentShips, latency_ms, read_loop
from loadgen.recording import Report
from loadgen.replay import Log, Stats, replay


def run_reads(handler, ships, seconds=0.1, rate=500.0, max_in_flight=100):
    stats = ReadStats()

    async def go():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(base_url="http://watch", transport=transport) as client:
            stop_at = asyncio.get_running_loop().time() + seconds
            await read_loop(client, stats, rate, ships, stop_at=stop_at, max_in_flight=max_in_flight, rng=random.Random(1))

    asyncio.run(go())
    return stats


def ships_of(*mmsis):
    ships = RecentShips()
    for mmsi in mmsis:
        ships.add(mmsi)
    return ships


def test_reads_take_turns_between_all_positions_and_a_recent_ships_track():
    paths = []

    def handler(request):
        paths.append(request.url.path)
        return httpx.Response(200, json=[])

    stats = run_reads(handler, ships_of(230000001, 230000002))
    assert stats.sent == len(paths) > 10 and stats.ok == stats.sent and stats.errors == 0
    assert paths[0::2] == ["/v1/positions"] * len(paths[0::2])
    assert set(paths[1::2]) <= {"/v1/ships/230000001/track", "/v1/ships/230000002/track"}
    assert len(stats.latencies) == stats.ok


def test_failed_reads_are_counted_and_not_sent_again():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path == "/v1/positions":
            return httpx.Response(503)
        raise httpx.ConnectError("watch is down")

    stats = run_reads(handler, ships_of(230000001))
    assert stats.sent == len(calls) > 10
    assert stats.errors == stats.sent and stats.ok == 0 and stats.latencies == []


def test_before_any_report_was_sent_every_read_asks_for_all_positions():
    paths = []

    def handler(request):
        paths.append(request.url.path)
        return httpx.Response(200, json=[])

    run_reads(handler, RecentShips())
    assert paths and set(paths) == {"/v1/positions"}


def test_a_slow_watch_gets_no_more_than_max_in_flight_reads_at_once():
    waiting = 0
    most = 0

    async def handler(request):
        nonlocal waiting, most
        waiting += 1
        most = max(most, waiting)
        await asyncio.sleep(0.05)
        waiting -= 1
        return httpx.Response(200, json=[])

    stats = run_reads(handler, ships_of(230000001), seconds=0.2, rate=200.0, max_in_flight=3)
    assert most <= 3 and stats.skipped > 0
    assert stats.sent + stats.skipped >= 30


def test_the_replay_tells_the_reads_which_ships_it_sent(tmp_path):
    ships = RecentShips(size=2)
    items = [Report(i, {"mmsi": 230000000 + i, "time": 1000 + i, "lat": 60.0, "lon": 24.0}) for i in range(3)]
    log = Log(str(tmp_path / "run"))

    async def go():
        transport = httpx.MockTransport(lambda request: httpx.Response(202))
        async with httpx.AsyncClient(base_url="http://ingest", transport=transport) as client:
            await replay(items, client, log, Stats(), rate=1000.0, ships=ships)

    asyncio.run(go())
    log.close()
    assert {ships.pick(random.Random(seed)) for seed in range(20)} == {230000001, 230000002}


def test_latency_is_shown_in_milliseconds():
    assert latency_ms([]) == "p50 -  p95 -  max -"
    assert latency_ms([0.010, 0.020, 0.030, 0.040]) == "p50 25 ms  p95 40 ms  max 40 ms"
