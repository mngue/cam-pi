# WebRTC One-Encoder Spike

This disposable app tests whether Cat Cam can use one hardware H.264 encode for live WebRTC and pre-roll/event recording.

**Status: archived spike — not integrated into the main app.** The experiment succeeded (one hardware encode can feed live WebRTC and a rolling segment ring on a Pi 4 at ~832×624 / 15fps with acceptable CPU and temperature). Production Cat Cam stays on picamera2 + MJPEG + the existing recording pipeline. WebRTC would require a substantial GStreamer/WebRTC layer (see `app/gst_pipeline.py`) that is not worth the complexity for our use case.

Run on the Raspberry Pi, not on a laptop.

## Outcome (2026-06)

- **Validated:** single `v4l2h264enc` → tee → WebRTC peers + `splitmuxsink` segment ring; live audio via Opus; fake-motion event concat.
- **Observed load (one viewer):** ~30% CPU, ~110 MB RSS, ~44°C on Pi 4.
- **Not pursuing:** merging this into `backend/` — picamera2 integration, motion, settings, and MJPEG live view are simpler and sufficient on Tailscale.
- **To rerun:** `./scripts/check_pi_media.sh`, then `uv run uvicorn app.main:app --host 0.0.0.0 --port 8090`. Requires `gstreamer1.0-nice`.

## Package Check

```bash
./scripts/check_pi_media.sh
```

The spike needs:

- `libcamera-hello` can see the camera.
- `arecord -l` can see the microphone.
- GStreamer has `webrtcbin`, `nicesrc`, `dtlsenc`, `srtpenc`, `tee`, `queue`, `h264parse`, `rtph264pay`, `opusenc`, `appsink`, and at least one usable H.264 encoder.

If `nicesrc` is missing, install the libnice GStreamer plugin:

```bash
sudo apt install gstreamer1.0-nice
```

Without it, `webrtcbin` cannot request sink pads and browser Connect fails with a 503.

If `libcamerasrc` is unavailable, use a GStreamer source compatible with the installed Raspberry Pi OS image. If `v4l2h264enc` is unavailable, inspect the encoder list printed by the script and choose the hardware-backed encoder available on that Pi.

Recent GStreamer versions default `v4l2h264enc` to H.264 level 1.0, which cannot encode 720p and fails with `Failed to process frame`. The spike pipeline sets explicit NV12 input caps and `video/x-h264,level=(string)4` after the encoder.

## Low-Resolution Motion Analysis

The camera raw stream is split before encoding. One branch feeds the single shared `v4l2h264enc` used by recording and WebRTC. The other branch is sampling-only:

```text
raw_video. -> queue -> videorate -> video/x-raw,framerate=5/1 -> videoscale -> video/x-raw,width=320,height=240 -> appsink name=motion_sink
```

The branch reduces frame rate before scaling so the expensive resize work only runs on the 5fps analysis stream. `motion_sink` is configured with `emit-signals=true max-buffers=1 drop=true`, so slow analysis cannot build an unbounded queue. Each received sample increments `motion_frames_seen` on the pipeline controller. `/metrics` exposes this cumulative count; while the pipeline is running on a Raspberry Pi with GStreamer available, it should increase at roughly five frames per second. The count is for confirming that the analysis branch is alive only; the spike still uses the fake-motion endpoint to create events from the shared encoded segment ring.

## Audio

Live WebRTC audio uses one shared ALSA capture source and creates a per-peer Opus RTP branch for each browser connection. The ALSA device defaults to `hw:3,0` and can be overridden when starting the spike:

```bash
CAT_CAM_SPIKE_AUDIO_DEVICE=hw:3,0 uv run uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Audio requires that the configured ALSA capture device is visible to `arecord -l` on the Raspberry Pi. Browser playback is enabled by the Connect click, which allows the page to unmute the live media element during the user gesture.

## Fake Motion Pre-Roll Recording

The spike keeps a rolling segment branch under:

```text
spikes/webrtc-one-encoder/results/segments/
```

Segments are one-second `.mp4` files. The app prunes this ring opportunistically while it is running, keeping the newest 10 completed segment files and avoiding the newest file because it may still be open by `splitmuxsink`.

Click **Fake Motion** in the browser, or call:

```bash
curl -X POST http://localhost:8000/fake-motion
```

The trigger does not stop the GStreamer pipeline and does not disconnect WebRTC peers. It copies the newest 5 completed pre-roll segments, waits for 10 newly completed post-trigger segments, then concatenates those files into:

```text
spikes/webrtc-one-encoder/results/events/<timestamp>/video.mp4
```

Event creation uses the `ffmpeg` concat demuxer, so `ffmpeg` must be installed and available on `PATH`. Progress and failures are visible from `/metrics` as `event_recording_active`, `last_event_dir`, and `last_event_error`.

## Multi-Viewer Resource Test

Run this test on the Raspberry Pi after the package check passes. Start the app:

```bash
uv run uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open the page from three browser tabs or three devices, then click **Connect** in each one. Keep all viewers connected while checking:

```bash
curl http://localhost:8000/metrics
```

`/metrics` includes process CPU, process RSS memory, Pi temperature when `/sys/class/thermal/thermal_zone0/temp` exists, current viewer count, cumulative motion-analysis frames, retained completed recording segments, and fake-motion event status:

```json
{
  "cpu_percent": 0.0,
  "memory_mb": 0.0,
  "temperature_c": null,
  "viewer_count": 3,
  "motion_frames_seen": 0,
  "segments_retained": 0,
  "event_recording_active": false
}
```

`segments_retained` counts completed retained `.mp4` files in `results/segments/` after pruning. It intentionally excludes the newest segment file because `splitmuxsink` may still be writing it. `recording_segments` remains available as the total `.mp4` file count in that directory.

For the report, copy the template and fill in local observations from the Pi:

```bash
cp results/report-template.md results/report-local.md
```

Do not commit filled local reports or generated `.mp4` files.
