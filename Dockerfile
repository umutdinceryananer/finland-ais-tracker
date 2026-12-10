FROM python:3.13-slim

# The pod's file system is read-only (deploy/base/deployment.yaml), so Python must not try to
# write its compiled files. Log lines go out at once, not when a buffer is full. In the cluster
# a Job applies the migrations before the pods start (deploy/migrate/), so tracker itself does
# not.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MIGRATE_ON_START=0 \
    METRICS_PORT=9090

# Not root: the pod runs as this user (deploy/base/deployment.yaml).
RUN useradd --uid 10001 --no-create-home app
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY tracker tracker
COPY migrations migrations
USER 10001
CMD ["python", "-m", "tracker"]
