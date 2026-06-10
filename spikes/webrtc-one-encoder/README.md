# WebRTC One-Encoder Spike

This disposable app tests whether Cat Cam can use one hardware H.264 encode for live WebRTC and pre-roll/event recording.

Run on the Raspberry Pi, not on a laptop.

## Package Check

```bash
./scripts/check_pi_media.sh
```

The spike needs:

- `libcamera-hello` can see the camera.
- `arecord -l` can see the microphone.
- GStreamer has `webrtcbin`, `tee`, `queue`, `h264parse`, `rtph264pay`, `opusenc`, and at least one usable H.264 encoder.

If `libcamerasrc` is unavailable, use a GStreamer source compatible with the installed Raspberry Pi OS image. If `v4l2h264enc` is unavailable, inspect the encoder list printed by the script and choose the hardware-backed encoder available on that Pi.
