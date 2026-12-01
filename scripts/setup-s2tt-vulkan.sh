#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
runtime="$PWD/.runtime-envs/s2tt-vulkan"
UV_PROJECT_ENVIRONMENT="$runtime" .tools/uv sync --locked --no-dev --extra s2tt-vulkan --group s2tt-build --python .venv/bin/python
PYTHONPATH=src "$runtime/bin/python" scripts/build_s2tt_vulkan.py
