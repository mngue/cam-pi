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

## Audio

Live WebRTC audio uses one shared ALSA capture source and creates a per-peer Opus RTP branch for each browser connection. The ALSA device defaults to `hw:3,0` and can be overridden when starting the spike:

```bash
CAT_CAM_SPIKE_AUDIO_DEVICE=hw:3,0 uv run uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Audio requires that the configured ALSA capture device is visible to `arecord -l` on the Raspberry Pi. Browser playback is enabled by the Connect click, which allows the page to unmute the live media element during the user gesture.
