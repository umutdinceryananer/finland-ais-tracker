"""tracker's metrics for Prometheus (infra #34).

They are served on a port of their own. The agent in the cluster reads every container port
that is named metrics (infra bastion/monitoring/README.md).

tracker answers no requests, so these count what happens to a report.
"""

from prometheus_client import (
    CollectorRegistry,
    Counter,
    GCCollector,
    Histogram,
    PlatformCollector,
    ProcessCollector,
    start_http_server,
)


class Metrics:
    def __init__(self) -> None:
        # A registry of its own and not the library's global one, so that two trackers in one
        # process, as in the tests, do not count into each other.
        self.registry = CollectorRegistry()
        ProcessCollector(registry=self.registry)
        PlatformCollector(registry=self.registry)
        GCCollector(registry=self.registry)

        # result is what tracker did with the report: saved, duplicate, invalid or requeued.
        self.reports = Counter(
            "tracker_reports_total",
            "Reports taken off the queue, by what tracker did with them.",
            ["result"],
            registry=self.registry,
        )
        self.save_duration = Histogram(
            "tracker_save_duration_seconds",
            "How long saving one report took, a failed save too.",
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
            registry=self.registry,
        )

    def serve(self, host: str, port: int) -> None:
        """Serves /metrics in a thread of its own, next to tracker."""
        start_http_server(port, addr=host, registry=self.registry)
