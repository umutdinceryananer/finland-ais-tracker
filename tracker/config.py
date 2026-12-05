import logging
import os

EXCHANGE = "ais.reports"
QUEUE = "ais.reports"
ROUTING_KEY = "report"

# A query on a connection to a rebooted PostgreSQL gets no answer. Give up
# after 10 seconds and let RabbitMQ deliver the report again.
CONNECT_TIMEOUT = 10
COMMAND_TIMEOUT = 10


def rabbitmq_url() -> str:
    return os.environ.get("RABBITMQ_URL", "amqp://guest:guest@localhost:5672/")


def database_url() -> str:
    return os.environ.get(
        "DATABASE_URL",
        "postgresql://postgres:tracker@localhost:5433/postgres",
    )


def prefetch() -> int:
    return int(os.environ.get("PREFETCH", "50"))


def pool_size() -> int:
    """Connections one tracker opens. The cluster allows 50 in all, shared with watch."""
    size = int(os.environ.get("DB_POOL_SIZE", "5"))
    if size < 1:
        raise ValueError("DB_POOL_SIZE must be at least 1")
    return size


def log_level() -> int:
    name = os.environ.get("LOG_LEVEL", "INFO").upper()
    value = getattr(logging, name, None)
    if not isinstance(value, int):
        raise ValueError(f"LOG_LEVEL must be a log level, not {name}")
    return value


def retry_seconds() -> float:
    """How long to wait before a failed write goes back on the queue."""
    return float(os.environ.get("RETRY_SECONDS", "1"))


def migrate_on_start() -> bool:
    """Whether tracker applies its migrations when it starts.

    On a laptop it does, so `python -m tracker` makes its own tables. In the cluster a Job
    applies them before the new pods start (deploy/migrate/), and the image sets
    MIGRATE_ON_START=0.
    """
    return os.environ.get("MIGRATE_ON_START", "1") != "0"
