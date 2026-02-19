#!/bin/bash
set -e

cd "$(dirname "$0")"
source backend/.venv/bin/activate
cd frontend
# skip build if passing skip-build env var
if [[ -z "$SKIP_BUILD" ]]; then
  echo "Building frontend..."
  npm run build
else
  echo "Skipping frontend build"
fi
cd ..

echo "Starting Cat Cam server..."
cd backend
uvicorn main:app --host 0.0.0.0 --port 8000
