import json
import logging
import sys

from watch import logs


def record(message: str, **extra) -> logging.LogRecord:
    made = logging.LogRecord("watch.test", logging.INFO, __file__, 1, message, None, None)
    made.__dict__.update(extra)
    return made


def test_a_line_is_json_with_what_was_passed_along():
    line = json.loads(logs.JsonFormatter().format(record("GET / 200", status=200, duration_ms=1.5)))
    assert line["level"] == "INFO"
    assert line["logger"] == "watch.test"
    assert line["message"] == "GET / 200"
    assert line["status"] == 200
    assert line["duration_ms"] == 1.5
    assert line["time"].endswith("+00:00")
    assert "request_id" not in line


def test_a_line_carries_the_id_of_the_request():
    token = logs.request_id.set("r-1")
    try:
        line = json.loads(logs.JsonFormatter().format(record("a track could not be read")))
    finally:
        logs.request_id.reset(token)
    assert line["request_id"] == "r-1"


def test_an_error_keeps_its_traceback():
    try:
        raise RuntimeError("something nobody thought of")
    except RuntimeError:
        failed = record("the request failed")
        failed.exc_info = sys.exc_info()
    line = json.loads(logs.JsonFormatter().format(failed))
    assert "RuntimeError: something nobody thought of" in line["error"]


def test_uvicorns_copy_for_a_terminal_is_left_out():
    started = record("Started", color_message="\x1b[32mStarted")
    line = json.loads(logs.JsonFormatter().format(started))
    assert "color_message" not in line
