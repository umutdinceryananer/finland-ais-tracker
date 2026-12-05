import os
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request

from .broker import PublishError, Publisher
from .models import Accepted, Report


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.publisher = Publisher(
        url=os.environ.get("RABBITMQ_URL", "amqp://guest:guest@localhost:5672/"),
        confirm_timeout=float(os.environ.get("CONFIRM_TIMEOUT_SECONDS", "5")),
    )
    yield
    await app.state.publisher.close()


app = FastAPI(title="Ship Tracker ingest", lifespan=lifespan)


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
