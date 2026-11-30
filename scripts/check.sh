#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ -x venv/bin/python ]]; then
  PYTHON="venv/bin/python"
elif [[ -x venv/Scripts/python.exe ]]; then
  PYTHON="venv/Scripts/python.exe"
else
  PYTHON="python3"
fi

echo "==> Running ruff lint..."
"$PYTHON" -m ruff check .

echo "==> Running pytest..."
"$PYTHON" -m pytest -q

if [[ -f frontend/package.json ]]; then
  echo "==> Checking frontend..."
  (cd frontend && npm run lint && npm run typecheck && npm test -- --run)
fi

if [[ -f scheduler-go/go.mod ]] && command -v go >/dev/null 2>&1; then
  echo "==> Checking Go scheduler & reclaimer..."
  (cd scheduler-go && go vet ./... && go test ./...)
fi

echo "All checks passed."
