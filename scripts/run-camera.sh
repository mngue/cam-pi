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

echo "Starting camera server (API only, no frontend)..."
cd "$ROOT/backend"
"$UV_BIN" run uvicorn main:app --host 0.0.0.0 --port 8000
