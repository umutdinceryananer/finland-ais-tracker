FROM python:3.13-slim

# The pod's file system is read-only (deploy/base/deployment.yaml), so Python must not try to
# write its compiled files. Log lines go out at once, not when a buffer is full.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8080 \
    METRICS_PORT=9090

# Not root: the pod runs as this user (deploy/base/deployment.yaml).
RUN useradd --uid 10001 --no-create-home app
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY watch watch
USER 10001
EXPOSE 8080 9090
CMD ["python", "-m", "watch"]
