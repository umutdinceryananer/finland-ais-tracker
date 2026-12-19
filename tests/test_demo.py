import pytest

from watch import demo
from watch.app import Position, Ship

pytestmark = pytest.mark.anyio


@pytest.fixture
def clock(monkeypatch):
    monkeypatch.setattr(demo.time, "time", lambda: 1_796_400_007.3)
    return 1_796_400_000  # the last 10 s step before that moment


async def test_the_ships_are_in_the_gulf_of_finland(clock):
    ships = await demo.DemoStore().latest()
    assert len(ships) == 200
    assert len({each["mmsi"] for each in ships}) == 200
    for each in ships:
        Ship.model_validate(each)
        assert each["time"] == clock
        assert 59.45 <= each["lat"] <= 60.05
        assert 23.0 <= each["lon"] <= 26.6


async def test_a_track_ends_at_the_latest_position(clock):
    store = demo.DemoStore()
    latest = (await store.latest())[7]
    track = await store.track(latest["mmsi"], 10, 5000)

    assert len(track) == 61
    assert [each["time"] for each in track] == list(range(clock - 600, clock + 1, 10))
    for each in track:
        Position.model_validate(each)
    assert {"mmsi": latest["mmsi"], **track[-1], "nav_status": 0} == latest
    assert track[0] != {**track[-1], "time": track[0]["time"]}  # the ship has moved


async def test_some_ships_lie_still_at_anchor_or_moored(clock):
    store = demo.DemoStore()
    ships = await store.latest()
    assert [sum(each["nav_status"] == status for each in ships) for status in (1, 5)] == [10, 10]
    for each in ships:
        assert (each["sog"] == 0) == (each["nav_status"] in (1, 5))
    still = next(each for each in ships if each["nav_status"] == 1)
    track = await store.track(still["mmsi"], 10, 5000)
    assert len({(each["lat"], each["lon"]) for each in track}) == 1


async def test_a_track_is_never_longer_than_asked(clock):
    store = demo.DemoStore()
    track = await store.track(230000001, 1440, 100)
    assert len(track) == 100
    assert track[-1]["time"] == clock


async def test_a_ship_that_is_not_made_up_has_no_track(clock):
    assert await demo.DemoStore().track(123456789, 60, 5000) == []
