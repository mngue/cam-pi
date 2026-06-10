#!/usr/bin/env bash
set -euo pipefail

echo "== Camera devices =="
libcamera-hello --list-cameras || true

echo
echo "== ALSA capture devices =="
arecord -l || true

echo
echo "== Required GStreamer plugins =="
for plugin in libcamerasrc v4l2h264enc h264parse rtph264pay webrtcbin nicesrc dtlsenc srtpenc alsasrc opusenc splitmuxsink tee queue appsink; do
  if gst-inspect-1.0 "$plugin" >/dev/null 2>&1; then
    echo "OK  $plugin"
  else
    echo "NO  $plugin"
  fi
done

echo
echo "== Candidate H.264 encoders =="
gst-inspect-1.0 | grep -Ei 'h264.*enc|enc.*h264' || true
