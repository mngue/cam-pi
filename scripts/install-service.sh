#!/bin/bash
set -e

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"

PNPM_BIN="${PNPM_BIN:-}"
if [[ -z "$PNPM_BIN" ]]; then
  if command -v pnpm >/dev/null 2>&1; then
    PNPM_BIN="$(command -v pnpm)"
  else
    echo "pnpm not found. Install pnpm or set PNPM_BIN=/path/to/pnpm." >&2
    exit 1
  fi
fi

cd "$PROJECT_DIR/frontend"
if [[ -z "$SKIP_BUILD" ]]; then
  echo "Building frontend..."
  "$PNPM_BIN" run build
else
  echo "Skipping frontend build"
fi
cd "$PROJECT_DIR"

SERVICE_NAME="catcam"
SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}.service"

echo "Creating systemd service..."
sudo tee "$SERVICE_FILE" > /dev/null <<EOF
[Unit]
Description=Cat Cam
After=network.target

[Service]
Type=simple
User=$(whoami)
WorkingDirectory=${PROJECT_DIR}
Environment=SKIP_BUILD=1
${NTFY_TOPIC:+Environment=NTFY_TOPIC=${NTFY_TOPIC}}
${CAMERA_USER:+Environment=CAMERA_USER=${CAMERA_USER}}
${CAMERA_PASS:+Environment=CAMERA_PASS=${CAMERA_PASS}}
ExecStart=${PROJECT_DIR}/scripts/run.sh
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

echo "Enabling and starting ${SERVICE_NAME}..."
sudo systemctl daemon-reload
sudo systemctl enable "$SERVICE_NAME"
sudo systemctl start "$SERVICE_NAME"

echo "Done! Service is running. Check status with:"
echo "  sudo systemctl status ${SERVICE_NAME}"
