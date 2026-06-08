# Pre-roll Camera Pipeline Design

## Goal

Add Blink-style motion clips that include the trigger moment by recording 5 seconds before detected motion plus the configured post-trigger duration. The change should also move the backend toward a single camera pipeline that can later support WebRTC live streaming without redesigning motion recording again.

## Current Problem

`CameraStateMachine` currently starts the camera in `MONITORING`, captures two JPEG frames one second apart, stops the camera, then runs motion detection. If motion is detected, it starts the camera again and records a new MP4.

That creates blind spots:

- Motion captured by the detection frames is not included in the saved video because recording starts afterward.
- Motion that happens while the camera is stopped during detection or sleep can be missed.
- MJPEG streaming, monitoring, and recording each directly drive camera lifecycle behavior, which will make WebRTC harder to add cleanly.

## Architecture

Introduce a backend-owned camera pipeline service that keeps Picamera2 running while monitoring and fans camera output to consumers:

```text
Camera Pipeline
  live frames / encoded video
      |
      +--> motion detector sampler
      +--> pre-roll recorder with 5s circular video buffer
      +--> current MJPEG stream, later replaceable by WebRTC
```

The state machine remains responsible for high-level states and transitions, but it stops owning the low-level start/stop cycle for each detection pass.

## Recording Flow

In `MONITORING`:

1. Start or resume the camera pipeline.
2. Keep a 5-second circular H.264 pre-roll buffer warm.
3. Sample frames from the running pipeline for motion detection.
4. Do not stop the camera between motion checks.

When motion is detected:

1. Transition to `RECORDING`.
2. Save the current circular pre-roll buffer.
3. Continue appending post-trigger video for `recording_duration`.
4. Finalize/remux the result to `recordings/{timestamp}/video.mp4`.
5. Write `thumbnail.jpg`, send notification, free disk space, insert the DB row, and run detection analysis as today.

The timestamped recording ID remains based on the trigger time. The resulting MP4 should play through the existing `/recordings/{id}` endpoint without frontend playback changes.

## Camera API Shape

Add a small service boundary around `camera.py`:

- `start_monitoring_pipeline(pre_roll_seconds: int)`: starts Picamera2 and the circular pre-roll encoder if needed.
- `capture_detection_frame() -> bytes`: returns a JPEG frame from the running pipeline for motion detection.
- `record_with_preroll(filepath: str, duration: float, pre_roll_seconds: int)`: writes the pre-roll buffer and post-trigger segment into one browser-playable MP4.
- `stop_monitoring_pipeline()`: stops camera resources when motion detection is disabled or the application shuts down.

The first implementation targets Picamera2's circular H.264 output. If the installed Picamera2 version or camera hardware cannot support that path reliably, use a fallback ring of short temporary H.264 segment files. In both paths, if browser-playable MP4 output requires an intermediate `.h264` file, the backend remuxes with ffmpeg and removes temporary files after successful finalization.

## State Machine Changes

`CameraStateMachine._monitor_loop` changes from cold polling to continuous monitoring:

- In `MONITORING`, call `start_monitoring_pipeline()` once, then repeatedly sample frames.
- Compare consecutive sampled frames with the existing `MotionDetector`.
- On trigger, call `record_with_preroll()` without stopping the camera first.
- After recording, return to `STREAMING` if viewers are present, otherwise return to `MONITORING`.
- If motion detection is disabled, stop the monitoring pipeline and sleep as the current code does.

`STREAMING` can continue using the existing MJPEG endpoint for now. The new camera service boundary should make MJPEG a consumer of the camera pipeline, so WebRTC can later replace or sit beside it.

## Settings

Add `pre_record_seconds: int = 5` to backend settings with validation range `0..15`. A value of `0` disables pre-roll while preserving the new continuous monitoring path.

Expose the setting in `SettingsModal` under recording settings. The existing recording duration remains the post-trigger duration.

## Audio

Initial scope is video pre-roll. Existing audio behavior can remain post-trigger only if the current ffmpeg audio path cannot participate in the circular buffer. If full audio pre-roll is later required, add a separate rolling audio buffer and mux it with the video pre-roll during finalization.

## Error Handling

- If pre-roll buffer setup fails, log the error and fall back to normal post-trigger recording instead of dropping the event.
- If remux/finalization fails, keep intermediate files for debugging and log the exact command/error.
- If the camera pipeline is already running for streaming, recording should reuse it rather than restarting the camera.
- Disk cleanup continues after each finalized recording as it does today.

## Testing

Backend tests should cover:

- `pre_record_seconds` settings validation and serialization.
- State-machine monitoring no longer calls `camera.stop()` between detection samples.
- Motion trigger calls the new `record_with_preroll()` API with `pre_record_seconds=5`.
- Recording DB insertion still happens after a pre-roll recording.
- Failure of pre-roll recording falls back to normal post-trigger recording.

Manual Pi verification should cover:

- Start service and confirm monitoring stays active without visible start/stop loops.
- Trigger motion and verify the saved clip includes about 5 seconds before the visible trigger.
- Play the saved MP4 in the existing UI.
- Confirm live MJPEG still works before and after a motion-triggered recording.

## WebRTC Implication

This design does not implement WebRTC. It deliberately creates the camera ownership boundary WebRTC needs: one long-lived camera pipeline with independent consumers for live viewing, motion detection, and recording. A future WebRTC change should add a WebRTC live-stream consumer without changing the pre-roll recorder or motion detector contracts.
