import os

EXCHANGE = "ais.reports"
QUEUE = "ais.reports"
ROUTING_KEY = "report"


def rabbitmq_url() -> str:
    return os.environ.get("RABBITMQ_URL", "amqp://guest:guest@localhost:5672/")


def database_url() -> str:
    return os.environ.get(
        "DATABASE_URL",
        "postgresql://postgres:tracker@localhost:5433/postgres",
    )


def prefetch() -> int:
    return int(os.environ.get("PREFETCH", "50"))


def retry_seconds() -> float:
    """How long to wait before a failed write goes back on the queue."""
    return float(os.environ.get("RETRY_SECONDS", "1"))
