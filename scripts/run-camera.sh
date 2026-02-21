#!/bin/bash
set -e

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

source backend/.venv/bin/activate

echo "Starting camera server (API only, no frontend)..."
cd "$ROOT/backend"
uvicorn main:app --host 0.0.0.0 --port 8000
