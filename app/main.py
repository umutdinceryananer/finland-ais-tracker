import os
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request

from .broker import PublishError, Publisher
from .metrics import Metrics
from .models import Accepted, Report

metrics = Metrics()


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


@app.post("/v1/reports", response_model=Accepted, status_code=202)
async def post_report(report: Report, publisher: Publisher = Depends(get_publisher)):
    try:
        await publisher.publish(
            report.model_dump_json(exclude_none=True).encode(),
            message_id=report.message_id,
        )
    except PublishError:
        # Not confirmed: the sender must retry. Never answer 2xx here.
        raise HTTPException(status_code=503, detail="report was not accepted by the queue")
    return Accepted(id=report.message_id)
