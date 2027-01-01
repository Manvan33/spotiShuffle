# Keep build and runtime on the same Python and Debian base.
FROM python:3.13.13-slim-trixie AS base
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app

FROM base AS builder
COPY --from=ghcr.io/astral-sh/uv:0.11.8 /uv /usr/local/bin/uv
ENV UV_PYTHON=/usr/local/bin/python3 \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-install-project --no-dev
COPY app.py main.py ./
COPY spotishuffle ./spotishuffle
COPY templates ./templates
COPY static ./static
RUN uv sync --frozen --no-dev

# Only application files and its virtual environment reach the runtime, not uv/uvx.
FROM base AS runtime
RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin app \
    && mkdir -p /data \
    && chown 10001:10001 /data
COPY --from=builder --chown=10001:10001 /app /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SPOTISHUFFLE_HOST=0.0.0.0 \
    SPOTISHUFFLE_PORT=5001 \
    SPOTISHUFFLE_PLAYERS_FILE=/data/players.json \
    SPOTIPY_CACHE_PATH=/data/.cache \
    SPOTISHUFFLE_SECURE_COOKIES=true
USER 10001:10001
EXPOSE 5001
CMD ["gunicorn", "--worker-class", "gevent", "--worker-connections", "2000", "--workers", "1", "--worker-tmp-dir", "/tmp", "--timeout", "120", "--error-logfile", "-", "--bind", "0.0.0.0:5001", "app:app"]
