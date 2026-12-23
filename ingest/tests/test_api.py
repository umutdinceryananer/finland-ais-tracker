from fastapi.testclient import TestClient

from app.broker import PublishError
from app.main import app, get_publisher, metrics

REPORT = {
    "mmsi": 230123456,
    "source": "recording",
    "time": 1730800000,
    "lat": 59.95,
    "lon": 24.9,
    "sog": 11.2,
    "cog": 90.5,
    "heading": 511,  # "not available" is common in the real feed
    "navStat": 0,
    "extra_field_from_feed": "ignored",
}


class FakePublisher:
    def __init__(self, fail=False):
        self.fail = fail
        self.sent = []
        self.request_ids = []

    async def publish(self, body, message_id, request_id=None):
        if self.fail:
            raise PublishError("no confirm")
        self.sent.append((body, message_id))
        self.request_ids.append(request_id)


def client_with(publisher):
    app.dependency_overrides[get_publisher] = lambda: publisher
    return TestClient(app)


def teardown_function():
    app.dependency_overrides.clear()


def test_valid_report_is_published_and_accepted():
    pub = FakePublisher()
    r = client_with(pub).post("/v1/reports", json=REPORT)
    assert r.status_code == 202
    assert r.json() == {"status": "accepted", "id": "230123456:1730800000"}
    body, message_id = pub.sent[0]
    assert message_id == "230123456:1730800000"
    assert b"extra_field_from_feed" not in body
    assert b'"lat":59.95' in body
    assert b'"source":"recording"' in body


def test_no_answer_without_confirm():
    r = client_with(FakePublisher(fail=True)).post("/v1/reports", json=REPORT)
    assert r.status_code == 503


def test_invalid_reports_are_rejected_and_not_published():
    pub = FakePublisher()
    c = client_with(pub)
    for bad in (
        {**REPORT, "lat": 95},
        {**REPORT, "lon": -181},
        {**REPORT, "mmsi": 123},
        {**REPORT, "sog": -1},
        {**REPORT, "source": "unknown"},
        {k: v for k, v in REPORT.items() if k != "time"},
        {k: v for k, v in REPORT.items() if k != "source"},
    ):
        assert c.post("/v1/reports", json=bad).status_code == 422
    assert pub.sent == []


def test_healthz():
    assert client_with(FakePublisher()).get("/healthz").json() == {"status": "ok"}


def count(status, path="/v1/reports", method="POST"):
    labels = {"method": method, "path": path, "status": status}
    return metrics.registry.get_sample_value("http_requests_total", labels) or 0.0


def test_requests_are_counted_by_status():
    before = {s: count(s) for s in ("202", "422", "503")}
    duration_before = (
        metrics.registry.get_sample_value(
            "http_request_duration_seconds_count", {"method": "POST", "path": "/v1/reports"}
        )
        or 0.0
    )

    assert client_with(FakePublisher()).post("/v1/reports", json=REPORT).status_code == 202
    assert client_with(FakePublisher()).post("/v1/reports", json={**REPORT, "lat": 95}).status_code == 422
    assert client_with(FakePublisher(fail=True)).post("/v1/reports", json=REPORT).status_code == 503

    assert count("202") == before["202"] + 1
    assert count("422") == before["422"] + 1
    assert count("503") == before["503"] + 1
    duration_after = metrics.registry.get_sample_value(
        "http_request_duration_seconds_count", {"method": "POST", "path": "/v1/reports"}
    )
    assert duration_after == duration_before + 3


def test_healthz_is_not_counted():
    before = count("200", path="/healthz", method="GET")
    client_with(FakePublisher()).get("/healthz")
    assert count("200", path="/healthz", method="GET") == before == 0.0


def test_a_request_id_goes_on_with_the_report_and_comes_back():
    pub = FakePublisher()
    r = client_with(pub).post("/v1/reports", json=REPORT, headers={"X-Request-Id": "demo-1"})
    assert r.status_code == 202
    assert r.headers["x-request-id"] == "demo-1"
    assert pub.request_ids == ["demo-1"]


def test_a_report_without_a_request_id_goes_on_without_one():
    pub = FakePublisher()
    r = client_with(pub).post("/v1/reports", json=REPORT)
    assert r.status_code == 202
    assert "x-request-id" not in r.headers
    assert pub.request_ids == [None]


def test_a_request_id_that_could_spoil_the_log_is_refused():
    pub = FakePublisher()
    c = client_with(pub)
    for bad in ("demo 1", "demo;1", "demo/1", "x" * 65, ""):
        assert c.post("/v1/reports", json=REPORT, headers={"X-Request-Id": bad}).status_code == 400
    assert pub.sent == []
