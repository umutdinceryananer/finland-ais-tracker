"""Starts watch: python -m watch"""

import uvicorn

from . import config, logs
from .app import create_app
from .demo import DemoStore
from .store import PostgresStore


def main() -> None:
    logs.setup(config.log_level())
    if config.demo():
        store = DemoStore()
    else:
        store = PostgresStore(
            config.database_url(), config.track_connections(), config.db_timeout_seconds()
        )
    app = create_app(
        store,
        refresh_seconds=config.refresh_seconds(),
        metrics_host=config.host(),
        metrics_port=config.metrics_port(),
    )
    uvicorn.run(
        app,
        host=config.host(),
        port=config.port(),
        # watch writes its own log lines, one for each request (logs.py, app.py).
        log_config=None,
        access_log=False,
        server_header=False,
        # Longer than the 90 s that Traefik keeps an unused connection to a pod. So it is always
        # Traefik that closes one, and it never sends a request into a connection that watch is
        # closing at that moment.
        timeout_keep_alive=120,
        # When Kubernetes stops the pod: finish the requests that are underway, 10 s at most.
        timeout_graceful_shutdown=10,
    )


if __name__ == "__main__":
    main()
