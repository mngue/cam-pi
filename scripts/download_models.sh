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

if [ ! -f "$PROTOTXT" ]; then
    echo "Downloading MobileNetSSD_deploy.prototxt..."
    curl -fsSL \
        "https://raw.githubusercontent.com/chuanqi305/MobileNet-SSD/master/MobileNetSSD_deploy.prototxt" \
        -o "$PROTOTXT"
    echo "  done ($(wc -c < "$PROTOTXT") bytes)"
fi

if [ ! -f "$CAFFEMODEL" ]; then
    echo "Downloading MobileNetSSD_deploy.caffemodel (~23 MB)..."
    # VOC-trained model from chuanqi305/MobileNet-SSD (includes person=15, cat=8)
    curl -fsSL -L \
        "https://drive.google.com/uc?export=download&id=0B3gersZ2cHIxRm5PMWRoTkdHdHc" \
        -o "$CAFFEMODEL"
    FILESIZE=$(wc -c < "$CAFFEMODEL" 2>/dev/null || echo "0")
    if [ "${FILESIZE:-0}" -lt 10000000 ]; then
        rm -f "$CAFFEMODEL"
        echo ""
        echo "  ERROR: Download failed — Google Drive returned an HTML page instead of the binary."
        echo "  This happens when Google Drive requires a browser-based confirmation."
        echo ""
        echo "  To download manually:"
        echo "    1. Open https://drive.google.com/file/d/0B3gersZ2cHIxRm5PMWRoTkdHdHc/view in a browser"
        echo "    2. Download the file and place it at:"
        echo "       $CAFFEMODEL"
        echo ""
        exit 1
    fi
    echo "  done (${FILESIZE} bytes)"
fi

echo "Models are ready in $MODELS_DIR"
