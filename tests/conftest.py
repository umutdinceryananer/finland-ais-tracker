import httpx
import pytest

from watch.app import create_app

from .fakes import FakeStore, position, ship


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def store():
    return FakeStore(
        ships=[ship(230111111, 1000), ship(276222222, 1060, sog=None, cog=None, heading=None)],
        tracks={230111111: [position(880), position(940), position(1000)]},
    )


@pytest.fixture
def app(store):
    # The app is not started here, so nothing reads the positions in the background. A test
    # reads them when it wants to, with app.state.snapshot.refresh().
    return create_app(store)


@pytest.fixture
async def client(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://watch") as client:
        yield client
