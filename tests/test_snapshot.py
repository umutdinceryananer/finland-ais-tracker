import asyncio
import contextlib
import gzip
import json
import logging

import pytest

from watch.metrics import Metrics
from watch.snapshot import Snapshot
from watch.store import Unavailable

from .fakes import FakeStore, ship

pytestmark = pytest.mark.anyio


async def test_the_answer_is_made_once_and_compressed(store):
    snapshot = Snapshot(store, Metrics())
    assert snapshot.answer is None

    assert await snapshot.refresh() is True
    answer = snapshot.answer
    assert json.loads(answer.body) == {"read_at": answer.read_at, "ships": store.ships}
    assert gzip.decompress(answer.gzipped) == answer.body
    assert answer.ships == 2


async def test_no_ships_is_an_answer_too():
    snapshot = Snapshot(FakeStore(), Metrics())
    assert await snapshot.refresh() is True
    assert json.loads(snapshot.answer.body)["ships"] == []


async def test_an_outage_is_logged_when_it_starts_and_when_it_ends(store, caplog):
    snapshot = Snapshot(store, Metrics())
    await snapshot.refresh()

    with caplog.at_level(logging.INFO, logger="watch.snapshot"):
        store.error = Unavailable("no answer")
        for _ in range(3):
            assert await snapshot.refresh() is False
        store.error = None
        assert await snapshot.refresh() is True
        assert await snapshot.refresh() is True

    levels = [record.levelname for record in caplog.records if record.name == "watch.snapshot"]
    assert levels == ["WARNING", "INFO"]


async def test_any_error_keeps_the_positions(store):
    snapshot = Snapshot(store, Metrics())
    await snapshot.refresh()
    kept = snapshot.answer

    store.error = RuntimeError("something nobody thought of")
    assert await snapshot.refresh() is False
    assert snapshot.answer is kept


async def test_run_goes_on_after_a_read_that_failed():
    class FailsTwice(FakeStore):
        reads = 0

        async def latest(self):
            self.reads += 1
            if self.reads <= 2:
                raise Unavailable("no answer")
            return [ship(230111111, 1000)]

    store = FailsTwice()
    snapshot = Snapshot(store, Metrics())
    running = asyncio.create_task(snapshot.run(0.01))
    try:
        async with asyncio.timeout(5):
            while snapshot.answer is None:
                await asyncio.sleep(0.01)
    finally:
        running.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await running

    assert store.reads >= 3
    assert snapshot.answer.ships == 1
