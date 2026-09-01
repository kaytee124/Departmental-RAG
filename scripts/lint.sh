#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

echo "==> Linting with Ruff"
uv run ruff check app tests
uv run ruff format --check app tests

echo "==> Lint passed"
