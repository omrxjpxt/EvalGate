FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY pyproject.toml ./
COPY app ./app

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir .


FROM python:3.12-slim AS runtime

LABEL org.opencontainers.image.title="evalgate-backend" \
      org.opencontainers.image.description="EvalGate FastAPI API server and ARQ async worker"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    PORT=8000

RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 evalgate \
    && useradd --system --uid 10001 --gid evalgate --home-dir /app --shell /usr/sbin/nologin evalgate

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY pyproject.toml alembic.ini ./
COPY alembic ./alembic
COPY app ./app

RUN chown -R root:evalgate /app \
    && chmod -R u=rwX,g=rX,o-rwx /app

USER 10001:10001

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import os, pathlib, sys, urllib.request; cmd = pathlib.Path('/proc/1/cmdline').read_bytes(); args = [p.rsplit(b'/', 1)[-1] for p in cmd.split(bytes([0])) if p]; p = int(os.environ.get('PORT', '8000')); import redis; from app.core.config import get_settings; ok = redis.Redis.from_url(get_settings().redis_url.get_secret_value(), socket_timeout=3).ping() if (b'arq' in args or b'WorkerSettings' in cmd) else (urllib.request.urlopen(f'http://127.0.0.1:{p}/healthz', timeout=3).status == 200); sys.exit(0 if ok else 1)"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
