"""watch's metrics for Prometheus (infra #31).

They are served on a port of their own, which Traefik does not pass on. The agent in the cluster
reads every container port that is named metrics (infra bastion/monitoring/README.md).

The two request metrics have no "watch" in their names on purpose. A service that uses the same
names and labels shows up in the same dashboard panels, told apart by the label job.
"""

from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    GCCollector,
    Histogram,
    PlatformCollector,
    ProcessCollector,
    start_http_server,
)


class Metrics:
    def __init__(self) -> None:
        # A registry of its own and not the library's global one, so that two apps in one
        # process, as in the tests, do not count into each other.
        self.registry = CollectorRegistry()
        ProcessCollector(registry=self.registry)
        PlatformCollector(registry=self.registry)
        GCCollector(registry=self.registry)

        # path is the route as it is written, like /v1/ships/{mmsi}/track, and never the path
        # of the request, so that every ship does not become a time series of its own.
        self.requests = Counter(
            "http_requests_total",
            "Requests answered, by method, route and status. Without the health checks.",
            ["method", "path", "status"],
            registry=self.registry,
        )
        self.duration = Histogram(
            "http_request_duration_seconds",
            "Time from a request's arrival to the end of its answer.",
            ["method", "path"],
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
            registry=self.registry,
        )

        self.ships = Gauge(
            "watch_ships",
            "Ships in the latest positions that watch holds in memory.",
            registry=self.registry,
        )
        self.read_at = Gauge(
            "watch_positions_read_timestamp_seconds",
            "When watch last read the latest positions from the database, as Unix time.",
            registry=self.registry,
        )
        self.newest_report = Gauge(
            "watch_newest_report_timestamp_seconds",
            "The time of the newest report among the latest positions, as Unix time.",
            registry=self.registry,
        )
        self.read_duration = Histogram(
            "watch_positions_read_duration_seconds",
            "Time one read of the latest positions took, failed ones too.",
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
            registry=self.registry,
        )
        self.read_failures = Counter(
            "watch_positions_read_failures_total",
            "Reads of the latest positions that failed. watch then keeps the positions it has.",
            registry=self.registry,
        )

    def serve(self, host: str, port: int) -> None:
        """Serves /metrics in a thread of its own, next to the app."""
        start_http_server(port, addr=host, registry=self.registry)
