FROM python:3.11-slim

WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:0.13.1 /uv /bin/uv

ENV PYTHONUNBUFFERED=1 \
    UV_NO_CACHE=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    gcc \
    libffi-dev \
    libssl-dev \
    librdkafka-dev \
  && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN uv pip install --system --requirement requirements.txt

COPY app ./app
COPY migrations ./migrations

EXPOSE 8000 9102

ENV UVICORN_WORKERS=4 \
    PROMETHEUS_MULTIPROC_DIR=/tmp/prometheus-multiproc
# Start each container with an empty metrics directory (multiprocess mode).
CMD ["sh", "-c", "rm -rf \"$PROMETHEUS_MULTIPROC_DIR\" && mkdir -p \"$PROMETHEUS_MULTIPROC_DIR\" && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers ${UVICORN_WORKERS}"]
