#!/bin/bash
# Build backend/models/yolo11n_full_integer_quant_edgetpu.tflite for the Coral.
#
# There is no reliable prebuilt download: the file comes from Ultralytics'
# `export(format="edgetpu")`, which needs Google's edgetpu_compiler, and that
# only ships for x86-64 Linux. So the export runs in an amd64 container: run
# this once on an x86 machine with Docker (or under QEMU emulation, slowly),
# then copy the .tflite into backend/models/ on each Coral node.
#
# IMGSZ sets the square input size (default 640). 640 gives distant subjects
# the same pixels as the CPU model; 320 is about 4x less compute but misses
# small subjects. The weights are the same size either way.
set -euo pipefail

IMGSZ="${IMGSZ:-640}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODELS_DIR="$SCRIPT_DIR/../backend/models"
MODEL_NAME="yolo11n_full_integer_quant_edgetpu.tflite"
mkdir -p "$MODELS_DIR"

if ! command -v docker >/dev/null 2>&1; then
    echo "ERROR: docker is required to run the export."
    exit 1
fi

docker run --rm --platform linux/amd64 \
    -v "$(cd "$MODELS_DIR" && pwd):/out" \
    python:3.11-slim bash -euo pipefail -c "
        apt-get update -qq
        apt-get install -y -qq curl gnupg libgl1 libglib2.0-0 >/dev/null
        curl -fsSL https://packages.cloud.google.com/apt/doc/apt-key.gpg \
            | gpg --dearmor -o /usr/share/keyrings/coral.gpg
        echo 'deb [signed-by=/usr/share/keyrings/coral.gpg] https://packages.cloud.google.com/apt coral-edgetpu-stable main' \
            > /etc/apt/sources.list.d/coral.list
        apt-get update -qq
        apt-get install -y -qq edgetpu-compiler >/dev/null
        pip install -q ultralytics
        cd /tmp
        yolo export model=yolo11n.pt format=edgetpu imgsz=$IMGSZ
        cp yolo11n_saved_model/$MODEL_NAME /out/
        chown $(id -u):$(id -g) /out/$MODEL_NAME
    "

echo "Wrote $MODELS_DIR/$MODEL_NAME"
