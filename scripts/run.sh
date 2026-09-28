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

# Preflight: the CPU detector needs the YOLO model (the Coral model is optional
# and has no download; see AGENTS.md).
if [[ ! -f "$ROOT/backend/models/yolo11n.onnx" ]]; then
  echo "⚠️  Subject detection model backend/models/yolo11n.onnx not found."
  echo "   Run:  make download-models"
  echo "   Post-recording detection is unavailable until it is installed."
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
