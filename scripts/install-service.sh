#!/bin/bash
set -e

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"

if [[ -n "$CAMERA_ONLY" ]]; then
  echo "Installing camera-only service (no frontend)..."
  RUN_SCRIPT="${PROJECT_DIR}/scripts/run-camera.sh"
  SERVICE_DESC="Cat Cam Camera"
  EXTRA_ENV=""
else
  cd "$PROJECT_DIR/frontend"
  # skip build if passing skip-build env var
  if [[ -z "$SKIP_BUILD" ]]; then
    echo "Building frontend..."
    npm run build
  else
    echo "Skipping frontend build"
  fi
  cd "$PROJECT_DIR"
  RUN_SCRIPT="${PROJECT_DIR}/scripts/run.sh"
  SERVICE_DESC="Cat Cam Hub"
  EXTRA_ENV="Environment=SKIP_BUILD=1"
fi

SERVICE_NAME="catcam"
SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}.service"

echo "Creating systemd service..."
sudo tee "$SERVICE_FILE" > /dev/null <<EOF
[Unit]
Description=${SERVICE_DESC}
After=network.target

[Service]
Type=simple
User=$(whoami)
WorkingDirectory=${PROJECT_DIR}
${EXTRA_ENV}
${NTFY_TOPIC:+Environment=NTFY_TOPIC=${NTFY_TOPIC}}
ExecStart=${RUN_SCRIPT}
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
