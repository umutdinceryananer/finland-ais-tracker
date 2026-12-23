FROM python:3.13-slim

# The pod's file system is read-only (deploy/base/deployment.yaml), so Python must not try to
# write its compiled files. Log lines go out at once, not when a buffer is full.
# The metrics server of ingest listens on METRICS_PORT; without it, it does not start.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    METRICS_PORT=9090

# Not root: the pod runs as this user (deploy/base/deployment.yaml).
RUN useradd --uid 10001 --no-create-home app
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
USER 10001
EXPOSE 8080
# --timeout-keep-alive: longer than the 90 s that Traefik keeps an unused connection to a pod,
#   so it is always Traefik that closes one, and never ingest under a request that is on its way.
# --timeout-graceful-shutdown: when the pod is told to stop, the requests that are underway get
#   10 s to finish.
# --no-access-log: at 50 reports a second a line for each request would fill the logs. What
#   ingest could not publish is still logged.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", \
     "--timeout-keep-alive", "120", "--timeout-graceful-shutdown", "10", \
     "--no-access-log", "--no-server-header"]
