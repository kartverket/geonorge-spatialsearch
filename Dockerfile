# syntax=docker/dockerfile:1
# API image: Python app + the prebuilt sample index (data/real.sqlite), served read-only.
# Base images pinned by tag and digest for reproducible builds.
FROM ghcr.io/astral-sh/uv:0.13.13 AS uv

FROM python:3.13.18-slim-bookworm AS python

# Build the virtualenv (non-editable, so the runtime stage needs only /app/.venv).
FROM python AS builder
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-editable
COPY config ./config

# Offline test suite in the same environment: docker build --target test .
FROM builder AS test
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-editable
COPY tests ./tests
RUN uv run --no-sync pytest -q -p no:warnings

FROM python AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN useradd --system --no-create-home --uid 10001 app && install -d -m 0555 /app/data
COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /app/config /app/config
COPY --chmod=0444 data/real.sqlite data/SHA256SUMS /app/data/
RUN cd /app/data && sha256sum -c SHA256SUMS && stat -c '%a %U %n' /app/data /app/data/*
USER app
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
    CMD ["/app/.venv/bin/python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"]
CMD ["/app/.venv/bin/gss", "--config", "config/datasets.yaml", "--db", "data/real.sqlite", \
     "serve", "--host", "0.0.0.0", "--port", "8000", "--read-only", "--root-path", "/api"]
