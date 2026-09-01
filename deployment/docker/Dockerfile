# syntax=docker/dockerfile:1

FROM python:3.12-slim AS builder

WORKDIR /app

# Install uv via PyPI — avoids ghcr.io auth issues on some networks
RUN pip install --no-cache-dir uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv

COPY pyproject.toml uv.lock README.md alembic.ini ./
COPY app ./app

RUN uv sync --frozen --no-dev

FROM python:3.12-slim AS runtime

WORKDIR /app

RUN groupadd --system app && useradd --system --gid app --home /app app

COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /app/app /app/app
COPY pyproject.toml README.md alembic.ini ./

# Reconciliation drop/output folders — writable by the non-root user even
# when the Compose bind mount is not used.
RUN mkdir -p /app/data/reconciliation/incoming /app/data/reconciliation/output \
    && chown -R app:app /app/data

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    CLAUDE_CLIENT_MODE=mock \
    AUTH_PROVIDER_MODE=local

USER app

EXPOSE 8000

CMD ["gunicorn", "app.main:app", "-k", "uvicorn.workers.UvicornWorker", "-b", "0.0.0.0:8000", "-w", "2", "--access-logfile", "-", "--error-logfile", "-"]
