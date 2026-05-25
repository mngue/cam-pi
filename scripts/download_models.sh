#!/bin/bash
set -e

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
    curl -fsSL \
        "https://drive.google.com/uc?export=download&id=0B3gersZ2cHIxRm5PMWRoTkdHdHc" \
        -o "$CAFFEMODEL"
    FILESIZE=$(wc -c < "$CAFFEMODEL")
    if [ "$FILESIZE" -lt 10000000 ]; then
        rm "$CAFFEMODEL"
        echo "  ERROR: Download failed (got ${FILESIZE} bytes, expected ~23 MB)."
        echo "  Download manually: https://github.com/chuanqi305/MobileNet-SSD"
        exit 1
    fi
    echo "  done (${FILESIZE} bytes)"
fi

echo "Models are ready in $MODELS_DIR"
