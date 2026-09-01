#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

echo "==> Running tests"
uv run pytest tests/ -v

echo "==> Tests passed"
