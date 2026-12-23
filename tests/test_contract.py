"""The API against its own OpenAPI schema (infra #51).

FastAPI writes the schema from the models in watch/app.py. Schemathesis reads it from the app,
makes up requests from it, valid ones and broken ones, and checks every answer: no 5xx, only
status codes that the schema names, and a body in the shape that the schema gives. The
database is the fake one of the other tests.
"""

import asyncio

import schemathesis
from hypothesis import settings

from watch.app import create_app

from .fakes import FakeStore, position, ship

store = FakeStore(
    ships=[ship(230111111, 1000), ship(276222222, 1060, sog=None, cog=None, heading=None, nav_status=None)],
    tracks={230111111: [position(880), position(940), position(1000)]},
)
app = create_app(store)
# The app is not started, so the positions are read here once, as the running app does first.
asyncio.run(app.state.snapshot.refresh())

schema = schemathesis.openapi.from_asgi("/openapi.json", app)


@schema.parametrize()
@settings(max_examples=200, deadline=None)
def test_api_keeps_to_its_schema(case):
    case.call_and_validate()
