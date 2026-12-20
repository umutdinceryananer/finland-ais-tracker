"""The API against its own OpenAPI schema (infra #51).

FastAPI writes the schema from the models in app/models.py. Schemathesis reads it from the app,
makes up requests from it, valid ones and broken ones, and checks every answer: no 5xx, only
status codes that the schema names, and a body in the shape that the schema gives. The queue is
the fake one of test_api.py, so this needs no RabbitMQ.
"""

import schemathesis
from hypothesis import settings

from app.main import app, get_publisher
from tests.test_api import FakePublisher

schema = schemathesis.openapi.from_asgi("/openapi.json", app)


def setup_module():
    app.dependency_overrides[get_publisher] = lambda: FakePublisher()


def teardown_module():
    app.dependency_overrides.clear()


@schema.parametrize()
@settings(max_examples=200, deadline=None)
def test_api_keeps_to_its_schema(case):
    # Left out on purpose: the check that every request outside the schema is rejected. pydantic
    # turns some values into the right type, for example 0 into false or "5" into 5, and we keep
    # that so that a small change in the feed does not lose reports. What must be rejected (a
    # wrong MMSI, a missing field, an unknown source) is in test_api.py.
    case.call_and_validate(excluded_checks=[schemathesis.checks.negative_data_rejection])
