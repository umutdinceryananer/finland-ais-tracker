import logging
import os
import time
import re
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response

from .broker import PublishError, Publisher
from .metrics import Metrics
from .models import Accepted, Problem, Report

metrics = Metrics()

# A report that comes with the header X-Request-Id gets a log line with that id, and the id goes
# on with the report to tracker, which logs it too. So one report can be followed through both
# in Loki (infra #37). Other reports get no line: 50 a second would fill the logs.
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ingest")

# What an id may be. It goes into the log and into the message, so nothing else is let through.
REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Without METRICS_PORT nothing is served, which is right for a laptop.
    port = os.environ.get("METRICS_PORT")
    if port:
        metrics.serve("0.0.0.0", int(port))
    app.state.publisher = Publisher(
        url=os.environ.get("RABBITMQ_URL", "amqp://guest:guest@localhost:5672/"),
        confirm_timeout=float(os.environ.get("CONFIRM_TIMEOUT_SECONDS", "5")),
    )
    yield
    await app.state.publisher.close()


app = FastAPI(title="Ship Tracker ingest", lifespan=lifespan)


@app.middleware("http")
async def observe(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    route = request.scope.get("route")
    # Kubernetes asks /healthz all the time, so it is not counted.
    if route is not None and route.path != "/healthz":
        metrics.requests.labels(request.method, route.path, str(response.status_code)).inc()
        metrics.duration.labels(request.method, route.path).observe(time.perf_counter() - started)
    return response


def get_publisher(request: Request) -> Publisher:
    return request.app.state.publisher


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}


# Every answer that the route can give is in the schema, so a client knows all of them.
# tests/test_contract.py checks that against the app.
@app.post(
    "/v1/reports",
    response_model=Accepted,
    status_code=202,
    responses={
        400: {"model": Problem, "description": "X-Request-Id has other characters, or more than 64"},
        503: {"model": Problem, "description": "The queue did not confirm the report: send it again"},
    },
)
async def post_report(
    report: Report,
    response: Response,
    publisher: Publisher = Depends(get_publisher),
    # The pattern only goes into the schema. The check below still answers 400, as before.
    x_request_id: str | None = Header(
        default=None, json_schema_extra={"pattern": f"^{REQUEST_ID.pattern}$"}
    ),
):
    if x_request_id is not None and not REQUEST_ID.fullmatch(x_request_id):
        raise HTTPException(
            status_code=400,
            detail="X-Request-Id may have letters, digits, - and _ only, at most 64 of them",
        )
    try:
        await publisher.publish(
            report.model_dump_json(exclude_none=True).encode(),
            message_id=report.message_id,
            request_id=x_request_id,
        )
    except PublishError:
        if x_request_id:
            log.warning("request %s: report %s not accepted, the queue did not confirm it", x_request_id, report.message_id)
        # Not confirmed: the sender must retry. Never answer 2xx here.
        raise HTTPException(status_code=503, detail="report was not accepted by the queue")
    if x_request_id:
        response.headers["X-Request-Id"] = x_request_id
        log.info("request %s: report %s accepted", x_request_id, report.message_id)
    return Accepted(id=report.message_id)
