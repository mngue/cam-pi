#!/bin/bash
set -e

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

source backend/.venv/bin/activate

cd frontend
# skip build if passing skip-build env var
if [[ -z "$SKIP_BUILD" ]]; then
  echo "Building frontend..."
  npm run build
else
  echo "Skipping frontend build"
fi

echo "Starting Cat Cam server..."
cd "$ROOT/backend"
uvicorn main:app --host 0.0.0.0 --port 8000
