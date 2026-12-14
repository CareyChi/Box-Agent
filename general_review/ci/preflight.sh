#!/usr/bin/env bash

set -euo pipefail

skip_tests=false
if [[ "${1:-}" == "--skip-tests" ]]; then
  skip_tests=true
fi

echo "[G1.1] Install locked dependencies"
uv sync --frozen --all-extras

echo "[G1.2] Compile Python sources"
uv run python -m compileall -q box_agent

if [[ "$skip_tests" == false ]]; then
  echo "[G1.3] Run the Box-Agent test suite"
  bash general_review/ci/test.sh
fi

echo "[G1.4] Build source and wheel distributions"
uv build
