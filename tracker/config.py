import logging
import os

EXCHANGE = "ais.reports"
QUEUE = "ais.reports"
ROUTING_KEY = "report"

# A query on a connection to a rebooted PostgreSQL gets no answer. Give up
# after 10 seconds and let RabbitMQ deliver the report again. A connection to
# RabbitMQ or PostgreSQL that is taken and then gets no answer is given up after
# as long, so tracker stops and starts again instead of waiting without end.
CONNECT_TIMEOUT = 10
COMMAND_TIMEOUT = 10

# A machine that dies does not close its connections, so silence is the only sign. tracker and
# RabbitMQ send each other a heartbeat, and tracker gives a connection up after
# (HEARTBEAT + 1) * 3 seconds without one: after 18 s. With the library's 60 it is 183 s, as
# ingest showed (infra #38). RabbitMQ gives a silent tracker up after 2 to 3 heartbeats, and
# only then hands the reports that it held to another one. RabbitMQ advises against less than 5.
HEARTBEAT = 5
# How long tracker waits before it tries again to connect. The library's default is 5.
RECONNECT = 1

# How long a connection to PostgreSQL may lie unused before tracker closes it. One whose machine
# died looks fine until it is used, and then costs a report 20 s.
DB_IDLE_SECONDS = 60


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


def metrics_port() -> int:
    """The port that serves /metrics, for the agent in the cluster.

    0 is off, which is the default on a laptop. The image sets 9090.
    """
    return int(os.environ.get("METRICS_PORT", "0"))


def ready_file() -> str | None:
    """The file that tracker writes once it reads the queue, and removes when it stops.

    tracker answers no requests, so in the cluster Kubernetes looks for this file to know that
    a new pod works (deploy/base/deployment.yaml). Not set on a laptop, and then no file is
    written.
    """
    return os.environ.get("READY_FILE") or None
