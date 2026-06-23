#!/bin/bash
set -e

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

UV_BIN="${UV_BIN:-}"
if [[ -z "$UV_BIN" ]]; then
  if command -v uv >/dev/null 2>&1; then
    UV_BIN="$(command -v uv)"
  elif [[ -x "$HOME/.local/bin/uv" ]]; then
    UV_BIN="$HOME/.local/bin/uv"
  else
    echo "uv not found. Install uv or set UV_BIN=/path/to/uv." >&2
    exit 1
  fi
fi

# Preflight: check that MobileNet-SSD model files are present
PROTOTXT="$ROOT/backend/models/MobileNetSSD_deploy.prototxt"
CAFFEMODEL="$ROOT/backend/models/MobileNetSSD_deploy.caffemodel"
if [[ ! -f "$PROTOTXT" || ! -f "$CAFFEMODEL" ]]; then
  echo "⚠️  Subject detection model files not found."
  echo "   Run:  bash scripts/download_models.sh"
  echo "   Detection features will be disabled until models are installed."
  echo ""
fi

cd frontend
# skip build if passing skip-build env var
if [[ -z "$SKIP_BUILD" ]]; then
  PNPM_BIN="${PNPM_BIN:-}"
  if [[ -z "$PNPM_BIN" ]]; then
    if command -v pnpm >/dev/null 2>&1; then
      PNPM_BIN="$(command -v pnpm)"
    else
      echo "pnpm not found. Install pnpm or set PNPM_BIN=/path/to/pnpm." >&2
      exit 1
    fi
  fi

  echo "Building frontend..."
  "$PNPM_BIN" run build
else
  echo "Skipping frontend build"
fi

echo "Starting Cat Cam server..."
cd "$ROOT/backend"
"$UV_BIN" run uvicorn catcam.app:app --host 0.0.0.0 --port 8000
