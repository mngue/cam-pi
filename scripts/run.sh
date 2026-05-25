#!/bin/bash
set -e

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# Preflight: check that MobileNet-SSD model files are present
PROTOTXT="$ROOT/backend/models/MobileNetSSD_deploy.prototxt"
CAFFEMODEL="$ROOT/backend/models/MobileNetSSD_deploy.caffemodel"
if [[ ! -f "$PROTOTXT" || ! -f "$CAFFEMODEL" ]]; then
  echo "⚠️  Subject detection model files not found."
  echo "   Run:  bash scripts/download_models.sh"
  echo "   Detection features will be disabled until models are installed."
  echo ""
fi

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
