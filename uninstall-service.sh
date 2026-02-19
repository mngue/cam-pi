#!/bin/bash
set -e

SERVICE_NAME="catcam"
SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}.service"

echo "Stopping and disabling ${SERVICE_NAME}..."
sudo systemctl stop "$SERVICE_NAME" 2>/dev/null || true
sudo systemctl disable "$SERVICE_NAME" 2>/dev/null || true
sudo rm -f "$SERVICE_FILE"
sudo systemctl daemon-reload

echo "Done! Service has been removed."
