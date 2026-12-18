#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

uv run ruff check .
uv run ruff format --check src tests ops-example zenrows-example
uv run pytest -q tests
uv run pytest -q ops-example/tests
