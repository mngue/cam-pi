from pathlib import Path
from threading import RLock
from time import monotonic_ns
from typing import Any


WIDTH = 1280
HEIGHT = 720
FRAMERATE = 15
RESULTS_DIR = Path(__file__).resolve().parents[1] / "results"


SEGMENTS_DIR = RESULTS_DIR / "segments"
SEGMENT_PATTERN = SEGMENTS_DIR / "%05d.mp4"
SEGMENT_MAX_SIZE_TIME_NS = 1_000_000_000
STOP_EOS_TIMEOUT_NS = 2_000_000_000
BUS_POLL_TIMEOUT_NS = 0


class PipelineController:
    def __init__(self) -> None:
        self._lock = RLock()
        self._pipeline: Any | None = None
        self._bus: Any | None = None
        self._gst: Any | None = None
        self._running = False
        self._pipeline_state = "stopped"
        self._viewer_count = 0
        self._error: str | None = None

    def start(self) -> None:
        with self._lock:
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
                bus = pipeline.get_bus()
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
                self._bus = None
                return

            self._pipeline = pipeline
            self._bus = bus
            self._running = True
            self._poll_bus(BUS_POLL_TIMEOUT_NS)
            if self._pipeline is not None and self._running:
                self._pipeline_state = self._current_pipeline_state()

    def stop(self) -> None:
        with self._lock:
            pipeline = self._pipeline
            gst = self._gst
            if pipeline is not None and gst is not None:
                self._send_eos_and_wait()
                pipeline.set_state(gst.State.NULL)

            self._pipeline = None
            self._bus = None
            self._running = False
            if self._pipeline_state != "error":
                self._pipeline_state = "stopped"

    def metrics(self) -> dict:
        with self._lock:
            self._poll_bus(BUS_POLL_TIMEOUT_NS)
            if (
                self._pipeline is not None
                and self._running
                and self._pipeline_state != "error"
            ):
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

    def _send_eos_and_wait(self) -> None:
        if self._pipeline is None or self._gst is None:
            return

        try:
            eos_sent = self._pipeline.send_event(self._gst.Event.new_eos())
        except Exception as exc:
            self._pipeline_state = "error"
            self._error = f"Failed to send EOS to GStreamer pipeline: {exc}"
            return

        if not eos_sent:
            self._pipeline_state = "error"
            self._error = "GStreamer pipeline rejected EOS during stop"
            return

        deadline = monotonic_ns() + STOP_EOS_TIMEOUT_NS
        while monotonic_ns() < deadline:
            remaining = max(0, deadline - monotonic_ns())
            message = self._pop_bus_message(remaining)
            if message is None:
                break
            if self._handle_bus_message(message, during_stop=True):
                return

        self._pipeline_state = "error"
        self._error = "Timed out waiting for GStreamer EOS during stop"

    def _poll_bus(self, timeout_ns: int) -> None:
        while True:
            message = self._pop_bus_message(timeout_ns)
            if message is None:
                return
            if self._handle_bus_message(message, during_stop=False):
                return
            timeout_ns = BUS_POLL_TIMEOUT_NS

    def _pop_bus_message(self, timeout_ns: int) -> Any | None:
        if self._bus is None or self._gst is None:
            return None

        try:
            return self._bus.timed_pop_filtered(
                timeout_ns,
                self._gst.MessageType.ERROR
                | self._gst.MessageType.EOS
                | self._gst.MessageType.STATE_CHANGED,
            )
        except Exception as exc:
            self._pipeline_state = "error"
            self._running = False
            self._error = f"Failed to read GStreamer bus: {exc}"
            self._clear_terminal_pipeline()
            return None

    def _handle_bus_message(self, message: Any, *, during_stop: bool) -> bool:
        if self._gst is None:
            return False

        if message.type == self._gst.MessageType.ERROR:
            self._set_error_from_message(message)
            return True

        if message.type == self._gst.MessageType.EOS:
            self._running = False
            if self._pipeline_state != "error":
                self._pipeline_state = "stopped" if during_stop else "eos"
            if not during_stop:
                self._clear_terminal_pipeline()
            return True

        if message.type == self._gst.MessageType.STATE_CHANGED:
            self._handle_state_changed_message(message)

        return False

    def _set_error_from_message(self, message: Any) -> None:
        try:
            error, debug = message.parse_error()
        except Exception as exc:
            self._error = f"GStreamer pipeline error; failed to parse bus message: {exc}"
        else:
            source = _message_source_name(message)
            detail = _error_message(error)
            self._error = f"GStreamer pipeline error from {source}: {detail}"
            if debug:
                self._error = f"{self._error} ({debug})"

        self._running = False
        self._pipeline_state = "error"
        self._clear_terminal_pipeline()

    def _clear_terminal_pipeline(self) -> None:
        pipeline = self._pipeline
        gst = self._gst

        if pipeline is not None and gst is not None:
            try:
                pipeline.set_state(gst.State.NULL)
            except Exception as exc:
                cleanup_error = (
                    f"Failed to set GStreamer pipeline NULL after terminal condition: {exc}"
                )
                if self._error:
                    self._error = f"{self._error}; {cleanup_error}"
                else:
                    self._error = cleanup_error
                self._pipeline_state = "error"

        self._running = False
        self._pipeline = None
        self._bus = None

    def _handle_state_changed_message(self, message: Any) -> None:
        if self._pipeline is None or getattr(message, "src", None) is not self._pipeline:
            return

        try:
            _, new_state, _ = message.parse_state_changed()
        except Exception:
            return

        self._pipeline_state = new_state.value_nick

    def _recording_segment_count(self) -> int:
        if not SEGMENTS_DIR.exists():
            return 0
        return sum(1 for path in SEGMENTS_DIR.glob("*.mp4") if path.is_file())


def _message_source_name(message: Any) -> str:
    source = getattr(message, "src", None)
    if source is None:
        return "unknown"

    get_name = getattr(source, "get_name", None)
    if get_name is None:
        return str(source)

    try:
        return str(get_name())
    except Exception:
        return str(source)


def _error_message(error: Any) -> str:
    message = getattr(error, "message", None)
    if message:
        return str(message)
    return str(error)


def _gst_string(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'
