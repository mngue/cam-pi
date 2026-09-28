#!/bin/bash
set -e

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"

# No frontend build here: scripts/deploy.sh builds once on the laptop and
# ships frontend/dist, so the Pis need no Node or pnpm.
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
${CATCAM_ALLOWED_NETWORKS:+Environment=CATCAM_ALLOWED_NETWORKS=${CATCAM_ALLOWED_NETWORKS}}
ExecStart=${PROJECT_DIR}/scripts/run.sh
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

echo "Enabling and starting ${SERVICE_NAME}..."
sudo systemctl daemon-reload
sudo systemctl enable "$SERVICE_NAME"
# A power cut before the unit is flushed leaves an empty file, which systemd
# treats as masked and silently skips at boot.
sync
sudo systemctl start "$SERVICE_NAME"

echo "Done! Service is running. Check status with:"
echo "  sudo systemctl status ${SERVICE_NAME}"
