# Inference toggle + Coral Edge TPU support

## Context
Subject detection (YOLO11n through ONNX Runtime on the CPU) runs after every recording in `RecordingAnalyzer.analyze()` (`backend/catcam/recordings/analyzer.py`), which starts from `_record` in `backend/catcam/state/machine.py:368`. Some nodes don't need it. Also, when a Coral USB Accelerator is plugged in, inference should run on it instead of the CPU.

Decisions:
- **When inference is disabled, skip analysis entirely.** The analyzer thread never starts and the trigger frame stays as the thumbnail.
- **Pick the Coral automatically.** If the Edge TPU delegate loads, use it. Otherwise fall back to the existing ONNX CPU path. There is no backend setting.

## Part 1: Inference toggle (small, no hardware risk)
- `backend/catcam/config/settings.py`: add `inference_enabled: bool = True` to `Settings`. Casting and persistence already work through `update()` and `save()`.
- `backend/catcam/state/machine.py` (~L368): start the analyzer thread only if `get_settings().inference_enabled`. Log at debug level when it is skipped.
- `frontend/src/types.ts`: add `inference_enabled: boolean` to `BackendSettings`.
- `frontend/src/components/SettingsModal.tsx`: add a "Detection" section with `<Separator />` and a `SwitchRow`, following the pattern at L189–194. Put it next to Motion Detection. Label it "Detect cats & people after recording", and show the active backend there (Part 2).
- Recordings made while inference is off keep `analyzed = false`. That already renders fine today, because it is the same state as when the model is missing.
- Tests:
  - `tests/test_settings.py`: default is True, and the value round-trips and persists (follow the pattern at L58–78).
  - `tests/test_state_preroll.py`: add a disabled-inference variant of the dispatch test at L207 that asserts `RecordingAnalyzer.analyze` is not called.

## Part 2: Coral Edge TPU backend
Refactor `backend/catcam/monitoring/detection.py` so preprocessing and model execution live behind a small backend interface. Postprocessing (threshold + `cv2.dnn.NMSBoxes`), `annotate()`, the `Detection` output and the `get_detector()` singleton contract stay the same, so the analyzer and its tests don't change.

- `_OnnxBackend`: the current code moved as is: 640 input, float, NCHW, output `(1,84,8400)` in pixels.
- `_EdgeTpuBackend`:
  - Loads `models/yolo11n_full_integer_quant_edgetpu.tflite` with `Interpreter(experimental_delegates=[load_delegate("libedgetpu.so.1")])`.
  - Input is 320 NHWC int8/uint8. Use the input tensor's quant params. Output is dequantized with its scale and zero point to `(1,84,2100)`. Box coordinates are normalized, so multiply by the input size before the shared postprocessing (or normalize both paths to fractions).
  - Both backends feed one `_postprocess(output, input_size)` function.
- `get_detector()`:
  - Tries Edge TPU first: the runtime import, the model file and `load_delegate` must all succeed. On any exception it logs why at info level and falls back to ONNX.
  - Records `detector.backend = "edgetpu" | "cpu"`.
  - Add `current_backend()`, which returns the loaded backend name or `None`.
- Runtime dependency: `ai-edge-litert` (the maintained tflite runtime; `pycoral` is dead and stops at Python 3.9). Add it as an **optional** dependency group (`coral`) so non-Coral nodes and macOS dev don't need it. Imports are lazy inside `_EdgeTpuBackend`.
- **Risk to verify first on the Pi:** check that an `ai-edge-litert` aarch64 wheel exists for Python 3.13 and that its delegate ABI works with `libedgetpu1-std`. If there is no wheel for 3.13, fall back to `tflite-runtime` community wheels (feranick builds), or put Coral support on hold. Do this spike before writing Part 2 code.
- System lib: add `install-coral` to the `Makefile`. It installs `libedgetpu1-std`, from the Coral apt repo or the feranick `.deb` for Bookworm/Trixie, plus the udev rules, then runs `uv sync --group coral`. It is not part of `install-backend-pi`.
- Model: extend `scripts/download_models.sh`, or add `scripts/export_edgetpu_model.sh`, to produce `yolo11n_full_integer_quant_edgetpu.tflite`. The source is `ultralytics` `YOLO("yolo11n.pt").export(format="edgetpu", imgsz=320)`, which needs x86 Linux or Docker for `edgetpu_compiler`. Prefer downloading a prebuilt file if a reliable one exists, otherwise document the one-time export. Use 320 because it fits the Edge TPU's on-chip SRAM, while 640 spills to the host and loses most of the speedup.
- Visibility:
  - Warm the detector at startup in a background thread from the app lifespan (`catcam/app.py`) when `inference_enabled` is set, so Coral detection happens at boot and is logged.
  - Add `inference_backend` to `/status`: `"edgetpu" | "cpu" | "disabled" | null` (`null` means still loading or unavailable).
  - The Settings "Detection" section shows it, e.g. "Running on Coral Edge TPU".
- Tests (`tests/test_detection.py`):
  - With the delegate import or load stubbed to raise, `get_detector()` falls back to ONNX.
  - `_postprocess` gives the same `Detection`s for an equivalent synthetic output from each backend's shape and coordinate convention.
  - Dequantization math on a fake int8 tensor.

## Suggested sequencing
Build Part 1 first on its own branch, then ship it. It is small and needs no hardware. Part 2 starts with the Pi-side runtime spike, since the only real unknown is whether Coral works on Python 3.13.

## Verification
- `cd backend && uv run pytest -v`, and `make lint` for the frontend.
- On the Pi, with inference off: trigger motion, confirm there is no `frames/` directory, `analyzed` stays false, and the toggle persists in `config.json`.
- On the Pi without the Coral: `/status` shows `inference_backend: "cpu"`, and analysis works as before.
- On the Pi with the Coral plugged in, after a restart:
  - `/status` shows `"edgetpu"` and the log names the delegate.
  - Recordings get detections and badges.
  - Compare analysis time per clip in the logs against CPU.
- Unplug the Coral and restart: it falls back to CPU cleanly.
