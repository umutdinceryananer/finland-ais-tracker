"""watch's settings, all from the environment. The defaults suit a laptop."""

import logging
import os


def database_url() -> str:
    """In the cluster this is the Secret postgres-watch: the read-only role, through pg-r.

    The default is the PostgreSQL of tracker's docker-compose.yml.
    """
    return os.environ.get("DATABASE_URL", "postgresql://postgres:tracker@localhost:5433/postgres")


def demo() -> bool:
    """WATCH_DEMO=1 serves made-up ships and needs no database. For work on the map page."""
    return os.environ.get("WATCH_DEMO", "") not in ("", "0")


def host() -> str:
    """The address watch listens on. The image sets 0.0.0.0, so that the pod answers the cluster."""
    return os.environ.get("HOST", "127.0.0.1")


def port() -> int:
    return int(os.environ.get("PORT", "8080"))


def metrics_port() -> int:
    """/metrics is served here, on a port of its own that Traefik does not pass on.

    0 is off, which is the default on a laptop, where 9090 is often the tunnel to Prometheus.
    The image sets 9090.
    """
    return int(os.environ.get("METRICS_PORT", "0"))


def refresh_seconds() -> float:
    """How often the latest positions are read again from the database."""
    return _positive("REFRESH_SECONDS", "2")


def db_timeout_seconds() -> float:
    """How long a connect or a query may take before watch gives up on that connection."""
    return _positive("DB_TIMEOUT_SECONDS", "1.5")


def track_connections() -> int:
    """Connections for the track queries. One more reads the latest positions.

    The cluster allows 50 connections in all, shared with tracker (infra #22).
    """
    value = int(os.environ.get("DB_CONNECTIONS", "2"))
    if value < 1:
        raise ValueError("DB_CONNECTIONS must be at least 1")
    return value


def log_level() -> int:
    name = os.environ.get("LOG_LEVEL", "INFO").upper()
    value = getattr(logging, name, None)
    if not isinstance(value, int):
        raise ValueError(f"LOG_LEVEL must be a log level, not {name}")
    return value


def _positive(name: str, default: str) -> float:
    value = float(os.environ.get(name, default))
    if value <= 0:
        raise ValueError(f"{name} must be more than 0")
    return value
