FROM python:3.13-slim

# Not root: the pod runs as this user (deploy/base/deployment.yaml).
RUN useradd --uid 10001 --no-create-home app
WORKDIR /app
COPY app.py .
USER 10001
EXPOSE 8080
CMD ["python", "app.py"]
