import asyncio
import logging
import re
import time

import pytest

from watch import app as watch_app
from watch.app import Positions, Track
from watch.store import Unavailable

from .fakes import position, ship

pytestmark = pytest.mark.anyio

TRACK_ROUTE = "/v1/ships/{mmsi}/track"


def counted(app, route: str, status: int) -> float | None:
    labels = {"method": "GET", "path": route, "status": str(status)}
    return app.state.metrics.registry.get_sample_value("http_requests_total", labels)


async def test_not_ready_before_the_first_read(client):
    assert (await client.get("/healthz")).status_code == 503
    assert (await client.get("/livez")).status_code == 200

    answer = await client.get("/v1/positions")
    assert answer.status_code == 503
    assert answer.headers["retry-after"] == "1"


async def test_positions_after_a_read(app, client, store):
    before = int(time.time())
    assert await app.state.snapshot.refresh() is True

    assert (await client.get("/healthz")).status_code == 200
    answer = await client.get("/v1/positions", headers={"Accept-Encoding": "identity"})
    assert answer.status_code == 200
    assert answer.headers["content-type"] == "application/json"
    assert answer.headers["cache-control"] == "no-store"
    assert "content-encoding" not in answer.headers

    body = Positions.model_validate(answer.json())
    assert before <= body.read_at <= int(time.time())
    assert answer.json()["ships"] == store.ships
    assert answer.json()["ships"][1]["sog"] is None


async def test_positions_compressed_for_a_client_that_takes_gzip(app, client, store):
    await app.state.snapshot.refresh()

    answer = await client.get("/v1/positions", headers={"Accept-Encoding": "gzip, deflate"})
    assert answer.headers["content-encoding"] == "gzip"
    assert answer.headers["vary"] == "Accept-Encoding"
    assert answer.json()["ships"] == store.ships

    refused = await client.get("/v1/positions", headers={"Accept-Encoding": "gzip;q=0, identity"})
    assert "content-encoding" not in refused.headers
    assert refused.json()["ships"] == store.ships


async def test_positions_stay_while_the_database_is_away(app, client, store):
    await app.state.snapshot.refresh()
    first = (await client.get("/v1/positions")).json()

    store.error = Unavailable("no answer")
    store.ships = []
    assert await app.state.snapshot.refresh() is False

    assert (await client.get("/healthz")).status_code == 200
    assert (await client.get("/v1/positions")).json() == first
    registry = app.state.metrics.registry
    assert registry.get_sample_value("watch_positions_read_failures_total") == 1
    assert registry.get_sample_value("watch_ships") == 2


async def test_positions_follow_the_database(app, client, store):
    await app.state.snapshot.refresh()
    store.ships = [ship(230111111, 1010), ship(276222222, 1060), ship(219333333, 1075)]
    await app.state.snapshot.refresh()

    answer = (await client.get("/v1/positions")).json()
    assert [each["mmsi"] for each in answer["ships"]] == [230111111, 276222222, 219333333]
    registry = app.state.metrics.registry
    assert registry.get_sample_value("watch_ships") == 3
    assert registry.get_sample_value("watch_newest_report_timestamp_seconds") == 1075


async def test_track(client, store):
    answer = await client.get("/v1/ships/230111111/track")
    assert answer.status_code == 200
    assert answer.headers["cache-control"] == "no-store"
    body = Track.model_validate(answer.json())
    assert body.mmsi == 230111111
    assert answer.json()["positions"] == [position(880), position(940), position(1000)]
    assert store.asked == [(230111111, 60, watch_app.MAX_TRACK_POSITIONS)]

    await client.get("/v1/ships/230111111/track?minutes=1440")
    assert store.asked[-1] == (230111111, 1440, watch_app.MAX_TRACK_POSITIONS)


async def test_track_of_a_ship_nobody_saw_is_empty(client):
    answer = await client.get("/v1/ships/999999999/track")
    assert answer.status_code == 200
    assert answer.json() == {"mmsi": 999999999, "positions": []}


@pytest.mark.parametrize(
    "path",
    [
        "/v1/ships/0/track",
        "/v1/ships/-5/track",
        "/v1/ships/1000000000/track",
        "/v1/ships/abc/track",
        "/v1/ships/230111111/track?minutes=0",
        "/v1/ships/230111111/track?minutes=1441",
        "/v1/ships/230111111/track?minutes=soon",
    ],
)
async def test_track_refuses_what_cannot_be_a_ship_or_a_time(client, store, path):
    assert (await client.get(path)).status_code == 422
    assert store.asked == []


async def test_track_while_the_database_is_away(app, client, store):
    store.error = Unavailable("no answer")
    answer = await client.get("/v1/ships/230111111/track")
    assert answer.status_code == 503
    assert answer.headers["retry-after"] == "1"
    assert counted(app, TRACK_ROUTE, 503) == 1


async def test_a_request_keeps_its_id(client):
    answer = await client.get("/livez", headers={"X-Request-Id": "load-17.b_2"})
    assert answer.headers["x-request-id"] == "load-17.b_2"


@pytest.mark.parametrize("given", [None, "", "two words", "x" * 65, "new\tline"])
async def test_a_request_without_a_usable_id_gets_one(client, given):
    headers = {} if given is None else {"X-Request-Id": given}
    answer = await client.get("/livez", headers=headers)
    assert re.fullmatch(r"[0-9a-f]{32}", answer.headers["x-request-id"])


async def test_requests_are_counted_by_route_and_not_by_ship(app, client):
    await client.get("/v1/ships/230111111/track")
    await client.get("/v1/ships/276222222/track")
    await client.get("/v1/ships/0/track")
    await client.get("/no/such/page")
    await client.get("/healthz")
    await client.get("/livez")

    assert counted(app, TRACK_ROUTE, 200) == 2
    assert counted(app, TRACK_ROUTE, 422) == 1
    assert counted(app, "other", 404) == 1
    registry = app.state.metrics.registry
    routes = {
        sample.labels["path"]
        for metric in registry.collect()
        if metric.name == "http_requests"
        for sample in metric.samples
    }
    assert routes == {TRACK_ROUTE, "other"}
    labels = {"method": "GET", "path": TRACK_ROUTE}
    assert registry.get_sample_value("http_request_duration_seconds_count", labels) == 3


async def test_a_request_writes_one_log_line(client, caplog):
    with caplog.at_level(logging.INFO, logger="watch.http"):
        answer = await client.get("/v1/ships/230111111/track?minutes=5")
        await client.get("/healthz")

    [line] = [record for record in caplog.records if record.name == "watch.http"]
    assert line.getMessage() == "GET /v1/ships/230111111/track 200"
    assert line.method == "GET"
    assert line.path == "/v1/ships/230111111/track"
    assert line.route == TRACK_ROUTE
    assert line.status == 200
    assert line.duration_ms >= 0
    assert answer.headers["x-request-id"]


async def test_a_request_that_fails_is_a_500_with_its_id(app, client, store, caplog):
    store.error = RuntimeError("something nobody thought of")
    with caplog.at_level(logging.INFO, logger="watch.http"):
        answer = await client.get("/v1/ships/230111111/track", headers={"X-Request-Id": "r-1"})

    assert answer.status_code == 500
    assert answer.json() == {"detail": "watch could not answer"}
    assert answer.headers["x-request-id"] == "r-1"
    assert counted(app, TRACK_ROUTE, 500) == 1
    assert any(record.exc_info for record in caplog.records)


async def test_the_page(client):
    answer = await client.get("/")
    assert answer.status_code == 200
    assert answer.headers["content-type"].startswith("text/html")
    assert answer.headers["cache-control"] == "no-cache"
    assert "/static/map.js" in answer.text

    assert (await client.get("/static/index.html")).status_code == 200
    script = await client.get("/static/map.js")
    assert script.status_code == 200
    assert "/v1/positions" in script.text
    assert (await client.get("/static/map.css")).status_code == 200
    assert (await client.get("/static/no-such-file.js")).status_code == 404


async def test_the_app_reads_the_positions_while_it_runs(store):
    app = watch_app.create_app(store, refresh_seconds=0.01)
    async with app.router.lifespan_context(app):
        deadline = time.monotonic() + 5
        while app.state.snapshot.answer is None and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        assert app.state.snapshot.answer is not None
        assert not store.closed
    assert store.closed
