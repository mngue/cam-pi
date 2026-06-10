from pathlib import Path
from typing import Any


WIDTH = 1280
HEIGHT = 720
FRAMERATE = 15
RESULTS_DIR = Path(__file__).resolve().parents[1] / "results"


SEGMENTS_DIR = RESULTS_DIR / "segments"
SEGMENT_PATTERN = SEGMENTS_DIR / "%05d.mp4"
SEGMENT_MAX_SIZE_TIME_NS = 1_000_000_000


class PipelineController:
    def __init__(self) -> None:
        self._pipeline: Any | None = None
        self._gst: Any | None = None
        self._running = False
        self._pipeline_state = "stopped"
        self._viewer_count = 0
        self._error: str | None = None

    def start(self) -> None:
        SEGMENTS_DIR.mkdir(parents=True, exist_ok=True)
        self._error = None

        if self._running:
            return

        try:
            import gi

            gi.require_version("Gst", "1.0")
            from gi.repository import Gst
        except (ImportError, ValueError) as exc:
            self._pipeline_state = "error"
            self._error = f"GStreamer is unavailable: {exc}"
            return

        Gst.init(None)
        self._gst = Gst

        try:
            pipeline = Gst.parse_launch(self._pipeline_description())
        except Exception as exc:
            self._pipeline_state = "error"
            self._error = f"Failed to create GStreamer pipeline: {exc}"
            return

        result = pipeline.set_state(Gst.State.PLAYING)
        if result == Gst.StateChangeReturn.FAILURE:
            pipeline.set_state(Gst.State.NULL)
            self._pipeline_state = "error"
            self._error = "Failed to start GStreamer pipeline"
            self._pipeline = None
            return

        self._pipeline = pipeline
        self._running = True
        self._pipeline_state = self._current_pipeline_state()

    def stop(self) -> None:
        if self._pipeline is not None and self._gst is not None:
            self._pipeline.set_state(self._gst.State.NULL)

        self._pipeline = None
        self._running = False
        self._pipeline_state = "stopped"

    def metrics(self) -> dict:
        if self._pipeline is not None:
            self._pipeline_state = self._current_pipeline_state()

        data = {
            "running": self._running,
            "viewer_count": self._viewer_count,
            "pipeline_state": self._pipeline_state,
            "recording_segments": self._recording_segment_count(),
        }
        if self._error is not None:
            data["error"] = self._error
        return data

    def _pipeline_description(self) -> str:
        location = _gst_string(str(SEGMENT_PATTERN))
        return (
            "libcamerasrc name=camera_source "
            f"! video/x-raw,width={WIDTH},height={HEIGHT},framerate={FRAMERATE}/1 "
            "! v4l2h264enc "
            "! h264parse config-interval=1 "
            "! tee name=encoded "
            "encoded. ! queue "
            "! rtph264pay config-interval=1 pt=96 "
            "! webrtcbin name=webrtc "
            "encoded. ! queue "
            f"! splitmuxsink max-size-time={SEGMENT_MAX_SIZE_TIME_NS} "
            f"location={location}"
        )

    def _current_pipeline_state(self) -> str:
        if self._pipeline is None or self._gst is None:
            return self._pipeline_state

        try:
            _, state, _ = self._pipeline.get_state(0)
        except Exception as exc:
            self._error = f"Failed to read GStreamer pipeline state: {exc}"
            return "error"

        return state.value_nick

    def _recording_segment_count(self) -> int:
        if not SEGMENTS_DIR.exists():
            return 0
        return sum(1 for path in SEGMENTS_DIR.glob("*.mp4") if path.is_file())


def _gst_string(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'
