"""watch's HTTP side: the latest position of every ship, one ship's track and the map page.

    GET /v1/positions                  the latest position of every ship, from memory
    GET /v1/ships/{mmsi}/track         one ship's positions up to its newest report
    GET /                              the map page, and its files under /static/
    GET /healthz, /livez               for Kubernetes, not served through Traefik

The README says what each one answers.
"""

import asyncio
import contextlib
import json
import logging
import re
import time
import uuid
from pathlib import Path as FilePath
from typing import Annotated

from fastapi import FastAPI, HTTPException, Path, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.datastructures import Headers, MutableHeaders

from . import logs
from .metrics import Metrics
from .snapshot import Snapshot
from .store import Unavailable

log = logging.getLogger("watch.http")

STATIC = FilePath(__file__).parent / "static"

# The most positions one track answers with. A ship that reports every 2 seconds, the fastest
# AIS allows, sends 1,800 an hour.
MAX_TRACK_POSITIONS = 5000

# Kubernetes asks these every few seconds. They are left out of the metrics and the logs, so
# that both show what users ask.
PROBES = {"/healthz", "/livez"}

# The positions change every few seconds, so no browser or proxy should keep an answer.
NO_STORE = {"Cache-Control": "no-store"}
TRY_AGAIN = {"Retry-After": "1", **NO_STORE}

_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")


class Position(BaseModel):
    time: int
    lat: float
    lon: float
    sog: float | None
    cog: float | None
    heading: int | None


class Ship(Position):
    mmsi: int
    nav_status: int | None


class Positions(BaseModel):
    read_at: int
    ships: list[Ship]


class Track(BaseModel):
    mmsi: int
    positions: list[Position]


class Problem(BaseModel):
    """The body of a 503, as FastAPI writes it for an HTTPException."""

    detail: str


class Observe:
    """Gives every request an id, counts it and writes one log line for it.

    The id is the request's X-Request-Id if it has a usable one, so that a caller can follow its
    request through the logs, and a new one otherwise. The answer carries it in the same header.
    """

    def __init__(self, app, metrics: Metrics) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        given = Headers(scope=scope).get("x-request-id", "")
        request_id = given if _REQUEST_ID.fullmatch(given) else uuid.uuid4().hex
        token = logs.request_id.set(request_id)
        started = time.perf_counter()
        status = 0

        async def send_with_id(message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Request-Id"] = request_id
            await send(message)

        try:
            try:
                await self.app(scope, receive, send_with_id)
            except Exception:
                log.exception("the request failed")
                if status:
                    # Part of an answer is already on its way. Let the server close the connection.
                    raise
                await JSONResponse({"detail": "watch could not answer"}, status_code=500)(
                    scope, receive, send_with_id
                )
            if scope["path"] not in PROBES:
                self._count(scope, status, time.perf_counter() - started)
        finally:
            logs.request_id.reset(token)

    def _count(self, scope, status: int, seconds: float) -> None:
        # The route as it is written, like /v1/ships/{mmsi}/track. A path that no route matched
        # could be anything, so all of those count as one.
        route = getattr(scope.get("route"), "path", None)
        if route is None:
            route = "/static" if scope["path"].startswith("/static/") else "other"
        method = scope["method"]
        self.metrics.requests.labels(method, route, str(status)).inc()
        self.metrics.duration.labels(method, route).observe(seconds)
        log.log(
            logging.WARNING if status >= 500 else logging.INFO,
            "%s %s %d",
            method,
            scope["path"],
            status,
            extra={
                "method": method,
                "path": scope["path"],
                "route": route,
                "status": status,
                "duration_ms": round(seconds * 1000, 1),
            },
        )


def _accepts_gzip(header: str) -> bool:
    for part in header.split(","):
        name, _, quality = part.partition(";")
        if name.strip().lower() == "gzip":
            return quality.replace(" ", "").lower() not in ("q=0", "q=0.0", "q=0.00", "q=0.000")
    return False


def create_app(
    store,
    *,
    refresh_seconds: float = 2.0,
    metrics_host: str = "127.0.0.1",
    metrics_port: int = 0,
) -> FastAPI:
    """The app on top of a store: store.PostgresStore in the cluster, demo.DemoStore for work on
    the page, a made-up one in the tests. The latest positions are read and the metrics are
    served only while the app runs, so the tests can do both by hand."""
    metrics = Metrics()
    snapshot = Snapshot(store, metrics)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        if metrics_port:
            metrics.serve(metrics_host, metrics_port)
        reading = asyncio.create_task(snapshot.run(refresh_seconds))
        try:
            yield
        finally:
            reading.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reading
            await store.close()

    app = FastAPI(
        title="watch",
        summary="The read API of the Ship Tracker.",
        lifespan=lifespan,
    )
    app.state.snapshot = snapshot
    app.state.metrics = metrics
    app.add_middleware(Observe, metrics=metrics)

    # Every answer that a route can give is in the schema, so a client knows all of them.
    # tests/test_contract.py checks that against the app.
    @app.get(
        "/v1/positions",
        response_model=Positions,
        responses={503: {"model": Problem, "description": "The positions are not read yet: ask again in a second"}},
    )
    async def positions(request: Request) -> Response:
        """The latest position of every ship, as watch read them at `read_at`."""
        answer = snapshot.answer
        if answer is None:
            raise HTTPException(503, "the positions are not read yet", headers=TRY_AGAIN)
        headers = {"Vary": "Accept-Encoding", **NO_STORE}
        if _accepts_gzip(request.headers.get("accept-encoding", "")):
            headers["Content-Encoding"] = "gzip"
            return Response(answer.gzipped, media_type="application/json", headers=headers)
        return Response(answer.body, media_type="application/json", headers=headers)

    @app.get(
        "/v1/ships/{mmsi}/track",
        response_model=Track,
        responses={503: {"model": Problem, "description": "The database gave no answer: ask again in a second"}},
    )
    async def track(
        mmsi: Annotated[int, Path(ge=1, le=999_999_999)],
        minutes: Annotated[int, Query(ge=1, le=1440)] = 60,
    ) -> Response:
        """One ship's positions of the `minutes` up to its newest report, oldest first.

        A ship that watch does not know has no positions. That is an empty list, not an error.
        """
        try:
            found = await store.track(mmsi, minutes, MAX_TRACK_POSITIONS)
        except Unavailable as exc:
            log.warning("a track could not be read: %s", exc)
            raise HTTPException(503, "the database gave no answer", headers=TRY_AGAIN) from exc
        body = json.dumps({"mmsi": mmsi, "positions": found}, separators=(",", ":"))
        return Response(body, media_type="application/json", headers=NO_STORE)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> Response:
        # Ready from the first read of the positions on, and then for good: while the database
        # is away, a pod that still answers /v1/positions is worth more than no pod at all.
        if snapshot.answer is None:
            return JSONResponse({"status": "the positions are not read yet"}, status_code=503)
        return JSONResponse({"status": "ok"})

    @app.get("/livez", include_in_schema=False)
    async def livez() -> Response:
        return JSONResponse({"status": "ok"})

    @app.get("/", include_in_schema=False)
    async def page() -> Response:
        # no-cache: the browser asks each time whether the page has changed, so a deploy shows.
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
