"""Log lines as JSON on standard output, one line for each event. Loki keeps them (infra #31).

Every line has time, level, logger and message. A line written while a request is answered also
has that request's request_id, and whatever the caller passed as extra={...} is added as it is.
"""

import contextvars
import json
import logging
import sys
from datetime import UTC, datetime

# The id of the request that is being answered. Each request runs in its own task, so one
# request never sees the id of another.
request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)

# What every log record has anyway. color_message is uvicorn's copy of its message for a terminal.
_OWN = set(logging.makeLogRecord({}).__dict__) | {"message", "asctime", "color_message"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        current = request_id.get()
        if current is not None:
            line["request_id"] = current
        for key, value in record.__dict__.items():
            if key not in _OWN:
                line[key] = value
        if record.exc_info:
            line["error"] = self.formatException(record.exc_info)
        return json.dumps(line, default=str)


def setup(level: int) -> None:
    """Sends every logger's lines, uvicorn's too, to standard output as JSON."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=level, handlers=[handler], force=True)
