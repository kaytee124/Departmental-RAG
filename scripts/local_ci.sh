#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

echo "==> Local CI: sync dependencies"
uv sync --group dev

echo "==> Local CI: lint"
./scripts/lint.sh

echo "==> Local CI: compose up postgres"
docker compose -f deployment/docker/docker-compose.local.yml up -d postgres

echo "==> Waiting for postgres"
for i in $(seq 1 30); do
  if docker compose -f deployment/docker/docker-compose.local.yml exec -T postgres pg_isready -U eap -d eap >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

echo "==> Local CI: alembic migrate"
uv run alembic upgrade head

echo "==> Local CI: test"
./scripts/test.sh

echo "==> Local CI: docker build"
docker build -f deployment/docker/Dockerfile -t enterprise-ai-platform-backend:local .

echo "==> Local CI: compose up"
docker compose -f deployment/docker/docker-compose.local.yml up -d --build

echo "==> Waiting for health"
for i in $(seq 1 45); do
  if curl -sf http://localhost:8001/health >/dev/null; then
    echo "==> Health check passed"
    echo "==> Local CI complete"
    exit 0
  fi
  sleep 1
done

echo "ERROR: health check failed after 45s"
docker compose -f deployment/docker/docker-compose.local.yml logs
exit 1
