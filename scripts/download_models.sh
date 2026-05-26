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

YOLO_MODEL="$MODELS_DIR/yolo11n.onnx"
YOLO_URL="https://huggingface.co/deepghs/yolos/resolve/main/yolo11n/model.onnx"
# Approximate size used for an integrity check after download.
YOLO_EXPECTED_BYTES=10000000

if [ ! -f "$YOLO_MODEL" ]; then
    echo "Downloading yolo11n.onnx (~10 MB)..."
    curl -fsSL "$YOLO_URL" -o "$YOLO_MODEL"
    FILESIZE=$(wc -c < "$YOLO_MODEL" 2>/dev/null || echo "0")
    if [ "${FILESIZE:-0}" -lt "$YOLO_EXPECTED_BYTES" ]; then
        rm -f "$YOLO_MODEL"
        echo "ERROR: Download appears incomplete (got ${FILESIZE} bytes, expected ~10 MB)."
        exit 1
    fi
    echo "  done (${FILESIZE} bytes)"
fi

# Clean up the old MobileNet-SSD model files if they're still hanging around.
for stale in MobileNetSSD_deploy.prototxt MobileNetSSD_deploy.caffemodel; do
    if [ -f "$MODELS_DIR/$stale" ]; then
        echo "Removing stale model file: $stale"
        rm -f "$MODELS_DIR/$stale"
    fi
done

echo "Models are ready in $MODELS_DIR"
