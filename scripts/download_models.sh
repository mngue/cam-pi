#!/bin/bash
set -e

# Verify curl is available
if ! command -v curl >/dev/null 2>&1; then
    echo "ERROR: curl is required but not installed."
    echo "  Install it with: sudo apt-get install curl"
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODELS_DIR="$SCRIPT_DIR/../backend/models"
mkdir -p "$MODELS_DIR"

PROTOTXT="$MODELS_DIR/MobileNetSSD_deploy.prototxt"
CAFFEMODEL="$MODELS_DIR/MobileNetSSD_deploy.caffemodel"

MIRROR="https://raw.githubusercontent.com/djmv/MobilNet_SSD_opencv/master"

if [ ! -f "$PROTOTXT" ]; then
    echo "Downloading MobileNetSSD_deploy.prototxt..."
    curl -fsSL "$MIRROR/MobileNetSSD_deploy.prototxt" -o "$PROTOTXT"
    echo "  done ($(wc -c < "$PROTOTXT") bytes)"
fi

if [ ! -f "$CAFFEMODEL" ]; then
    echo "Downloading MobileNetSSD_deploy.caffemodel (~23 MB)..."
    curl -fsSL "$MIRROR/MobileNetSSD_deploy.caffemodel" -o "$CAFFEMODEL"
    FILESIZE=$(wc -c < "$CAFFEMODEL" 2>/dev/null || echo "0")
    if [ "${FILESIZE:-0}" -lt 10000000 ]; then
        rm -f "$CAFFEMODEL"
        echo "ERROR: Download appears incomplete (got ${FILESIZE} bytes, expected ~23 MB)."
        exit 1
    fi
    echo "  done (${FILESIZE} bytes)"
fi

echo "Models are ready in $MODELS_DIR"
