import asyncio
import json
import os
import time

import httpx
import pytest

from loadgen.recording import Report
from loadgen import replay as replay_module
from loadgen.replay import Log, SetupError, Stats, classify, main, replay


def reports(n):
    return [Report(i, {"mmsi": 230000000 + i, "time": 1000 + i, "lat": 60.0, "lon": 24.0}) for i in range(n)]


def run_replay(tmp_path, handler, items, rate=1000.0, **options):
    log = Log(str(tmp_path / "run"))
    stats = Stats()

    async def go():
        async with httpx.AsyncClient(base_url="http://ingest", transport=httpx.MockTransport(handler)) as client:
            await replay(items, client, log, stats, rate=rate, first_backoff=0.001, **options)

    try:
        asyncio.run(go())
    finally:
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


@pytest.mark.parametrize(
    "status, verdict",
    [(200, "accepted"), (202, "accepted"), (400, "rejected"), (413, "rejected"), (422, "rejected")]
    + [(408, "retry"), (425, "retry"), (429, "retry"), (500, "retry"), (502, "retry"), (503, "retry")]
    + [(301, "setup"), (307, "setup"), (401, "setup"), (403, "setup"), (404, "setup"), (405, "setup")],
)
def test_what_an_answer_does_with_the_report(status, verdict):
    assert classify(status) == verdict


@pytest.mark.parametrize("status", [301, 401, 404])
def test_an_answer_about_the_address_stops_a_run_that_got_nothing_through(tmp_path, status):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status)

    with pytest.raises(SetupError, match=str(status)):
        run_replay(tmp_path, handler, reports(1000))
    assert len(calls) < 100  # at once, not after the last report


def test_a_404_after_the_first_accepted_report_is_sent_again(tmp_path):
    """Traefik answers 404 for a moment after its machine was hard-rebooted."""
    attempts = {}

    def handler(request):
        number = json.loads(request.content)["mmsi"] - 230000000
        attempts[number] = attempts.get(number, 0) + 1
        return httpx.Response(404 if number == 1 and attempts[number] == 1 else 202)

    stats = run_replay(tmp_path, handler, reports(3), rate=50.0)
    assert stats.accepted == 3 and stats.retries == 1 and stats.rejected == 0


def test_a_list_that_cannot_be_written_stops_the_run_at_once(tmp_path, monkeypatch):
    calls = []

    def disk_full(self, report, attempts):
        raise OSError("No space left on device")

    monkeypatch.setattr(Log, "accepted", disk_full)
    with pytest.raises(OSError, match="No space left"):
        run_replay(tmp_path, lambda request: calls.append(request) or httpx.Response(202), reports(1000))
    assert len(calls) < 100


def test_at_most_max_in_flight_reports_wait_for_an_answer(tmp_path):
    waiting = most = 0

    async def handler(request):
        nonlocal waiting, most
        waiting += 1
        most = max(most, waiting)
        await asyncio.sleep(0.02)
        waiting -= 1
        return httpx.Response(202)

    stats = run_replay(tmp_path, handler, reports(50), rate=10_000.0, max_in_flight=5)
    assert stats.accepted == 50 and most <= 5


def test_after_an_outage_the_replay_goes_on_at_the_stated_rate(tmp_path):
    first_attempt = {}

    def handler(request):
        now = time.monotonic()
        first_attempt.setdefault(json.loads(request.content)["mmsi"], now)
        began = min(first_attempt.values())
        if began + 0.1 <= now < began + 1.3:  # ingest is away for 1.2 s
            raise httpx.ConnectError("the app address is moving")
        return httpx.Response(202)

    stats = run_replay(tmp_path, handler, reports(30), rate=50.0, max_in_flight=5)
    assert stats.accepted == 30 and stats.paused_seconds > 1
    began = min(first_attempt.values())
    after = sorted(start for start in first_attempt.values() if start >= began + 1.3)
    # One report every 20 ms, not all at once. A fifth less for Windows timers, which can fire early.
    assert len(after) > 10 and after[-1] - after[0] >= 0.8 * 0.02 * (len(after) - 1)


def test_keeps_the_stated_rate(tmp_path):
    start = time.monotonic()
    stats = run_replay(tmp_path, lambda request: httpx.Response(202), reports(21), rate=100.0)
    assert stats.accepted == 21
    # 20 intervals of 10 ms. Windows timers can fire one clock tick, about 16 ms, early.
    assert time.monotonic() - start >= 0.18


@pytest.mark.parametrize(
    "option, value, message",
    [("--rate", "0", "must be more than 0"), ("--rate", "nan", "must be more than 0"), ("--rate", "fast", "invalid float value")]
    + [("--max-in-flight", "0", "must be more than 0"), ("--minutes", "-1", "must be more than 0")]
    + [("--timeout", "0", "must be more than 0"), ("--read-timeout", "0", "must be more than 0")]
    + [("--max-reads-in-flight", "0", "must be more than 0"), ("--read-rate", "-1", "must be 0 or more")],
)
def test_an_option_with_a_value_that_cannot_work(capsys, option, value, message):
    with pytest.raises(SystemExit) as stopped:
        main(["recording", option, value])
    assert stopped.value.code == 2 and f"argument {option}: {message}" in capsys.readouterr().err


def test_the_last_line_counts_what_could_not_be_read(tmp_path, monkeypatch, capsys):
    async def run(args, log, stats, reads):
        stats.sent, stats.unreadable = 1, 3

    monkeypatch.setattr(replay_module, "run", run)
    main([str(tmp_path), "--out", str(tmp_path / "runs")])
    assert "unreadable 3," in capsys.readouterr().out
