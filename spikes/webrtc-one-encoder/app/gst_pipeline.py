from dataclasses import dataclass
from datetime import UTC
from datetime import datetime
from hashlib import sha1
import os
from pathlib import Path
import re
import shutil
import subprocess
from threading import Event
from threading import RLock
from threading import Thread
from threading import current_thread
from time import monotonic
from time import monotonic_ns
from time import sleep
from typing import Any

import psutil


# Match backend/camera.py sensor mode (1640x1232 full FOV). Output is 4:3 and
# rounded to 16px for v4l2h264enc + browser H264 decode — 820x616 encodes on
# Pi but decoders show a black frame.
SENSOR_WIDTH = 1640
SENSOR_HEIGHT = 1232
SENSOR_RAW_DEPTH = 10
WIDTH = 832
HEIGHT = 624
FRAMERATE = 15
RESULTS_DIR = Path(__file__).resolve().parents[1] / "results"


SEGMENTS_DIR = RESULTS_DIR / "segments"
SEGMENT_PATTERN = SEGMENTS_DIR / "%05d.mp4"
SEGMENT_MAX_SIZE_TIME_NS = 1_000_000_000
SEGMENT_RETENTION_COUNT = 10
EVENTS_DIR = RESULTS_DIR / "events"
EVENT_PREROLL_SEGMENTS = 5
EVENT_POSTROLL_SEGMENTS = 10
EVENT_POSTROLL_TIMEOUT_SECONDS = EVENT_POSTROLL_SEGMENTS + 15
EVENT_SEGMENT_POLL_SECONDS = 0.25
STOP_EOS_TIMEOUT_NS = 2_000_000_000
BUS_POLL_TIMEOUT_NS = 0
ANSWER_ICE_TIMEOUT_NS = 10_000_000_000
GLIB_CALLBACK_TIMEOUT_SECONDS = 30.0
DEFAULT_AUDIO_DEVICE = "hw:3,0"
AUDIO_DEVICE_ENV = "CAT_CAM_SPIKE_AUDIO_DEVICE"
STUN_SERVER_ENV = "CAT_CAM_SPIKE_STUN_SERVER"


class PipelineError(RuntimeError):
    pass


@dataclass
class PeerSession:
    peer_id: str
    safe_id: str
    elements: list[Any]
    video_tee_src_pad: Any | None
    video_webrtc_sink_pad: Any | None
    audio_tee_src_pad: Any | None
    audio_webrtc_sink_pad: Any | None
    webrtc: Any
    video_rtp_packets: int = 0
    video_h264_buffers: int = 0
    video_probe_id: int | None = None
    video_h264_probe_id: int | None = None


class PipelineController:
    def __init__(self) -> None:
        self._lock = RLock()
        self._pipeline: Any | None = None
        self._bus: Any | None = None
        self._gst: Any | None = None
        self._running = False
        self._pipeline_state = "stopped"
        self._error: str | None = None
        self._peers: dict[str, PeerSession] = {}
        self._event_recording_active = False
        self._last_event_dir: str | None = None
        self._last_event_error: str | None = None
        self._last_segment_retention_error: str | None = None
        self._event_thread: Thread | None = None
        self._glib_loop: Any | None = None
        self._glib_thread: Thread | None = None
        self._starting = False
        self._process = psutil.Process()
        self.motion_frames_seen = 0
        self._last_segment_path: Path | None = None

    def _is_running(self) -> bool:
        with self._lock:
            return self._running

    def start(self) -> None:
        with self._lock:
            SEGMENTS_DIR.mkdir(parents=True, exist_ok=True)
            EVENTS_DIR.mkdir(parents=True, exist_ok=True)
            if self._running:
                self._prune_old_segments()
                return
            if self._starting:
                return
            if self._pipeline is not None or self._pipeline_state == "error":
                stale_pipeline = self._pipeline
                stale_gst = self._gst
                self._discard_pipeline_locked()
            else:
                stale_pipeline = None
                stale_gst = None
            self._error = None
            self._starting = True

        if stale_pipeline is not None and stale_gst is not None:
            self._release_pipeline(stale_pipeline, stale_gst)

        try:
            self._start_unlocked()
        finally:
            with self._lock:
                self._starting = False

    def _start_unlocked(self) -> None:
        try:
            import gi

            gi.require_version("Gst", "1.0")
            from gi.repository import Gst
        except (ImportError, ValueError) as exc:
            with self._lock:
                self._pipeline_state = "error"
                self._error = f"GStreamer is unavailable: {exc}"
            return

        Gst.init(None)
        with self._lock:
            self._gst = Gst

        self._ensure_glib_loop()
        _clear_segment_ring()

        try:
            pipeline = Gst.parse_launch(self._pipeline_description())
            self._configure_camera_source(pipeline, Gst)
            self._configure_segment_mux(pipeline, Gst)
            bus = pipeline.get_bus()
        except Exception as exc:
            with self._lock:
                self._pipeline_state = "error"
                self._error = f"Failed to create GStreamer pipeline: {exc}"
            return

        with self._lock:
            self._attach_bus_watch(bus)
            try:
                self._attach_motion_sink(pipeline)
            except Exception as exc:
                try:
                    bus.remove_signal_watch()
                except Exception:
                    pass
                self._pipeline_state = "error"
                self._error = f"Failed to create GStreamer pipeline: {exc}"
                pipeline.set_state(Gst.State.NULL)
                return

        try:
            self._run_on_glib_loop(
                lambda: self._set_pipeline_playing(pipeline, Gst),
            )
        except PipelineError as exc:
            with self._lock:
                self._pipeline_state = "error"
                self._error = str(exc)
            self._release_pipeline(pipeline, Gst)
            return

        with self._lock:
            self._pipeline = pipeline
            self._bus = bus
            self._running = True
            self._pipeline_state = self._current_pipeline_state()
            self._prune_old_segments()

    def _discard_pipeline_locked(self) -> None:
        self._cleanup_all_peers()
        self._detach_bus_watch()
        self._pipeline = None
        self._bus = None
        self._running = False

    def _release_pipeline(self, pipeline: Any, gst: Any) -> None:
        try:
            self._run_on_glib_loop(
                lambda: pipeline.set_state(gst.State.NULL),
            )
        except Exception:
            try:
                pipeline.set_state(gst.State.NULL)
            except Exception:
                pass

    def stop(self) -> None:
        with self._lock:
            stale_pipeline = self._pipeline
            stale_gst = self._gst
            self._discard_pipeline_locked()
            if self._pipeline_state != "error":
                self._pipeline_state = "stopped"

        if stale_pipeline is not None and stale_gst is not None:
            self._release_pipeline(stale_pipeline, stale_gst)

        self._stop_glib_loop()

    def metrics(self) -> dict:
        # File scans and pipeline state reads can block behind WebRTC setup;
        # keep the lock hold short so /metrics stays responsive.
        recording_segments = self._recording_segment_count()
        segments_retained = self._completed_segment_count()

        with self._lock:
            pipeline = self._pipeline
            gst = self._gst
            running = self._running
            pipeline_state = self._pipeline_state
            error = self._error
            data = {
                "running": running,
                "cpu_percent": float(self._process.cpu_percent(interval=None)),
                "memory_mb": self._process.memory_info().rss / (1024 * 1024),
                "temperature_c": _read_temperature_c(),
                "viewer_count": len(self._peers),
                "pipeline_state": pipeline_state,
                "recording_segments": recording_segments,
                "segments_retained": segments_retained,
                "event_recording_active": self._event_recording_active,
                "last_event_dir": self._last_event_dir,
                "last_event_error": self._last_event_error,
                "last_segment_retention_error": self._last_segment_retention_error,
                "motion_frames_seen": self.motion_frames_seen,
                "webrtc_video_rtp_packets": self._webrtc_video_rtp_packets(),
                "webrtc_video_h264_buffers": self._webrtc_video_h264_buffers(),
            }

        if (
            pipeline is not None
            and gst is not None
            and running
            and pipeline_state != "error"
        ):
            try:
                _, state, _ = pipeline.get_state(0)
                data["pipeline_state"] = state.value_nick
            except Exception as exc:
                data["pipeline_state"] = "error"
                data["error"] = f"Failed to read GStreamer pipeline state: {exc}"
        elif error is not None:
            data["error"] = error

        return data

    def trigger_fake_motion(self) -> dict:
        with self._lock:
            if self._event_recording_active:
                raise PipelineError("Fake motion event is already running")
            if (
                not self._running
                or self._pipeline is None
                or self._pipeline_state in {"error", "stopped", "eos"}
            ):
                raise PipelineError("Fake motion requires a running GStreamer pipeline")

            completed_segments = _completed_segment_files(SEGMENTS_DIR)
            if not completed_segments:
                raise PipelineError(
                    "Fake motion requires at least one completed pre-roll segment"
                )

            EVENTS_DIR.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            event_dir = _unique_event_dir(EVENTS_DIR, timestamp)
            event_segment_dir = event_dir / "segments"
            try:
                event_segment_dir.mkdir(parents=True, exist_ok=False)
                pre_roll = completed_segments[-EVENT_PREROLL_SEGMENTS:]
                baseline_index = _newest_completed_segment_index(
                    SEGMENTS_DIR,
                    completed_segments,
                )
                newest_completed = max(
                    completed_segments,
                    key=lambda path: path.stat().st_mtime_ns,
                )
                baseline_mtime_ns = newest_completed.stat().st_mtime_ns
                copied_pre_roll = [
                    _copy_segment(path, event_segment_dir) for path in pre_roll
                ]
            except OSError as exc:
                self._last_event_dir = str(event_dir)
                self._last_event_error = f"Failed to stage fake motion event: {exc}"
                raise PipelineError(self._last_event_error) from exc

            self._event_recording_active = True
            self._last_event_dir = str(event_dir)
            self._last_event_error = None

            self._event_thread = Thread(
                target=self._record_fake_motion_event,
                args=(event_dir, copied_pre_roll, baseline_index, baseline_mtime_ns),
                daemon=True,
                name="fake-motion-event",
            )
            self._event_thread.start()

            return {
                "event_recording_active": True,
                "event_dir": str(event_dir),
                "pre_roll_segments": len(copied_pre_roll),
                "post_roll_segments_target": EVENT_POSTROLL_SEGMENTS,
            }

    def create_answer(self, peer_id: str, offer_sdp: str) -> dict:
        try:
            import gi

            gi.require_version("Gst", "1.0")
            gi.require_version("GstSdp", "1.0")
            gi.require_version("GstWebRTC", "1.0")
            from gi.repository import Gst, GstSdp, GstWebRTC
        except (ImportError, ValueError) as exc:
            message = f"GStreamer WebRTC bindings are unavailable: {exc}"
            with self._lock:
                self._pipeline_state = "error"
                self._error = message
            raise PipelineError(message) from exc

        if not self._is_running():
            self.start()

        def work() -> dict:
            video_pt, audio_pt = _payload_types_from_offer(offer_sdp)
            with self._lock:
                if not self._running or self._pipeline is None:
                    message = self._error or "GStreamer pipeline is not running"
                    raise PipelineError(message)
                self._cleanup_peer(peer_id)
                session = self._create_peer_branch(
                    Gst,
                    peer_id,
                    video_pt=video_pt,
                    audio_pt=audio_pt,
                )
                self._peers[peer_id] = session

            return self._negotiate_webrtc_answer(
                Gst,
                GstSdp,
                GstWebRTC,
                session,
                offer_sdp,
            )

        try:
            return self._run_on_glib_loop(work)
        except Exception:
            with self._lock:
                self._cleanup_peer(peer_id)
            raise

    def disconnect_peer(self, peer_id: str) -> dict:
        with self._lock:
            self._cleanup_peer(peer_id)
        return self.metrics()

    def _pipeline_description(self) -> str:
        audio_device = _gst_string(os.environ.get(AUDIO_DEVICE_ENV, DEFAULT_AUDIO_DEVICE))
        return (
            "libcamerasrc name=camera_source "
            f"! video/x-raw,width={WIDTH},height={HEIGHT},format=NV12,"
            f"framerate={FRAMERATE}/1,interlace-mode=progressive,colorimetry=bt709 "
            "! tee name=raw_video "
            "raw_video. ! queue "
            '! v4l2h264enc extra-controls="controls,repeat_sequence_header=1,h264_profile=1" '
            "! video/x-h264,level=(string)4 "
            "! tee name=encoded allow-not-linked=true "
            "encoded. ! queue "
            "! h264parse config-interval=-1 "
            f"! splitmuxsink name=segment_mux max-size-time={SEGMENT_MAX_SIZE_TIME_NS} "
            "raw_video. ! queue leaky=downstream max-size-buffers=1 "
            "! videorate "
            "! video/x-raw,framerate=5/1 "
            "! videoscale "
            "! video/x-raw,width=320,height=240 "
            "! appsink name=motion_sink emit-signals=true max-buffers=1 drop=true "
            f"alsasrc device={audio_device} "
            "! audio/x-raw,rate=48000,channels=1 "
            "! audioconvert "
            "! audioresample "
            "! tee name=audio allow-not-linked=true"
        )

    def _configure_camera_source(self, pipeline: Any, gst: Any) -> None:
        camera = pipeline.get_by_name("camera_source")
        if camera is None:
            raise PipelineError("GStreamer pipeline does not contain libcamerasrc")

        sensor_config = gst.Structure.new_from_string(
            "sensor/config,"
            f"width={SENSOR_WIDTH},height={SENSOR_HEIGHT},depth={SENSOR_RAW_DEPTH}",
        )
        camera.set_property("sensor-config", sensor_config)

    def _configure_segment_mux(self, pipeline: Any, gst: Any) -> None:
        splitmux = pipeline.get_by_name("segment_mux")
        if splitmux is None:
            raise PipelineError("GStreamer pipeline does not contain splitmuxsink")

        self._last_segment_path = None
        splitmux.connect("format-location", self._on_splitmux_format_location)

    def _on_splitmux_format_location(
        self,
        _splitmux: Any,
        fragment_id: int,
    ) -> str:
        if fragment_id > 0:
            previous = SEGMENTS_DIR / f"{fragment_id - 1:05d}.mp4"
            Thread(
                target=_faststart_remux_inplace,
                args=(previous,),
                daemon=True,
                name=f"faststart-{fragment_id - 1:05d}",
            ).start()
        next_path = SEGMENTS_DIR / f"{fragment_id:05d}.mp4"
        self._last_segment_path = next_path
        return str(next_path)

    def _attach_motion_sink(self, pipeline: Any) -> None:
        motion_sink = pipeline.get_by_name("motion_sink")
        if motion_sink is None:
            raise PipelineError("GStreamer pipeline does not contain motion appsink")

        motion_sink.connect("new-sample", self._on_motion_sample)

    def _on_motion_sample(self, sink: Any) -> Any:
        sample = sink.emit("pull-sample")
        if sample is not None:
            with self._lock:
                self.motion_frames_seen += 1
        return self._gst.FlowReturn.OK if self._gst is not None else 0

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
            self._cleanup_all_peers()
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
        self._cleanup_all_peers()
        self._clear_terminal_pipeline()

    def _clear_terminal_pipeline(self) -> None:
        with self._lock:
            stale_pipeline = self._pipeline
            stale_gst = self._gst
            if self._pipeline_state != "error":
                self._pipeline_state = "error"
            self._discard_pipeline_locked()

        if stale_pipeline is not None and stale_gst is not None:
            self._release_pipeline(stale_pipeline, stale_gst)

    def _set_pipeline_playing(self, pipeline: Any, gst: Any) -> None:
        result = pipeline.set_state(gst.State.PLAYING)
        if result == gst.StateChangeReturn.FAILURE:
            raise PipelineError("Failed to start GStreamer pipeline")
        if result == gst.StateChangeReturn.ASYNC:
            pipeline.get_state(gst.CLOCK_TIME_NONE)

    def _log_answer_sdp(self, answer_sdp: str) -> None:
        import logging

        logger = logging.getLogger("uvicorn.error")
        for line in answer_sdp.splitlines():
            if line.startswith(("m=", "a=sendonly", "a=recvonly", "a=inactive")):
                logger.info("WebRTC answer SDP: %s", line)

    def _negotiate_webrtc_answer(
        self,
        gst: Any,
        gst_sdp: Any,
        gst_webrtc: Any,
        session: PeerSession,
        offer_sdp: str,
    ) -> dict:
        offer = self._session_description_from_sdp(
            gst_sdp,
            gst_webrtc,
            gst_webrtc.WebRTCSDPType.OFFER,
            offer_sdp,
        )

        remote_promise = gst.Promise.new()
        session.webrtc.emit("set-remote-description", offer, remote_promise)
        remote_promise.wait()

        answer_promise = gst.Promise.new()
        session.webrtc.emit("create-answer", None, answer_promise)
        answer_promise.wait()
        reply = answer_promise.get_reply()
        answer = reply.get_value("answer") if reply is not None else None
        if answer is None:
            raise PipelineError("GStreamer did not produce a WebRTC answer")

        local_promise = gst.Promise.new()
        session.webrtc.emit("set-local-description", answer, local_promise)
        local_promise.wait()
        self._wait_for_answer_ice_complete(session.webrtc)
        answer_sdp = self._local_description_sdp_text(session.webrtc, answer)
        answer_sdp = _ensure_h264_profile_level_in_answer(answer_sdp, offer_sdp)
        self._log_answer_sdp(answer_sdp)
        return {
            "sdp": answer_sdp,
            "type": "answer",
        }

    def _run_on_glib_loop(self, callback: Any) -> Any:
        if self._glib_thread is not None and current_thread() is self._glib_thread:
            return callback()

        import gi

        gi.require_version("GLib", "2.0")
        from gi.repository import GLib

        if self._glib_loop is None:
            raise PipelineError("GStreamer GLib loop is not running")

        done = Event()
        result: list[Any] = []
        error: list[BaseException] = []

        def idle_callback() -> bool:
            try:
                result.append(callback())
            except BaseException as exc:
                error.append(exc)
            finally:
                done.set()
            return False

        GLib.idle_add(idle_callback)
        if not done.wait(GLIB_CALLBACK_TIMEOUT_SECONDS):
            raise PipelineError("Timed out waiting for GStreamer GLib callback")

        if error:
            raise error[0]
        return result[0]

    def _ensure_glib_loop(self) -> None:
        if self._glib_thread is not None and self._glib_thread.is_alive():
            return

        import gi

        gi.require_version("GLib", "2.0")
        from gi.repository import GLib

        self._glib_loop = GLib.MainLoop()
        self._glib_thread = Thread(
            target=self._glib_loop.run,
            daemon=True,
            name="gst-glib-loop",
        )
        self._glib_thread.start()

    def _stop_glib_loop(self) -> None:
        loop = self._glib_loop
        thread = self._glib_thread
        self._glib_loop = None
        self._glib_thread = None
        if loop is not None:
            try:
                loop.quit()
            except Exception:
                pass
        if thread is not None:
            thread.join(timeout=1.0)
            if thread.is_alive():
                return

    def _attach_bus_watch(self, bus: Any) -> None:
        bus.add_signal_watch()
        bus.connect("message", self._on_bus_message_signal)

    def _detach_bus_watch(self) -> None:
        bus = self._bus
        if bus is None:
            return
        try:
            bus.remove_signal_watch()
        except Exception:
            pass

    def _on_bus_message_signal(self, _bus: Any, message: Any) -> None:
        with self._lock:
            if self._gst is None:
                return
            self._handle_bus_message(message, during_stop=False)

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

    def _completed_segment_count(self) -> int:
        return len(_completed_segment_files(SEGMENTS_DIR))

    def _prune_old_segments(self) -> None:
        completed = _completed_segment_files(SEGMENTS_DIR)
        if len(completed) <= SEGMENT_RETENTION_COUNT:
            return
        stale_segments = completed[:-SEGMENT_RETENTION_COUNT]
        for path in stale_segments:
            try:
                path.unlink()
            except FileNotFoundError:
                continue
            except OSError as exc:
                self._last_segment_retention_error = (
                    f"Failed to prune old segment {path.name}: {exc}"
                )
                return
        self._last_segment_retention_error = None

    def _record_fake_motion_event(
        self,
        event_dir: Path,
        copied_pre_roll: list[Path],
        baseline_index: int,
        baseline_mtime_ns: int,
    ) -> None:
        event_segment_dir = event_dir / "segments"
        post_roll: list[Path] = []
        seen_indices: set[int] = set()
        deadline = monotonic() + EVENT_POSTROLL_TIMEOUT_SECONDS

        try:
            while len(post_roll) < EVENT_POSTROLL_SEGMENTS:
                completed = _completed_segment_files(SEGMENTS_DIR)
                for source in completed:
                    index = _segment_index(source)
                    if index is None or index in seen_indices:
                        continue
                    try:
                        mtime_ns = source.stat().st_mtime_ns
                    except OSError:
                        continue
                    if mtime_ns <= baseline_mtime_ns and index <= baseline_index:
                        continue
                    try:
                        _faststart_remux_inplace(source)
                        post_roll.append(_copy_segment(source, event_segment_dir))
                    except FileNotFoundError:
                        continue
                    seen_indices.add(index)
                    if len(post_roll) >= EVENT_POSTROLL_SEGMENTS:
                        break

                with self._lock:
                    self._prune_old_segments()

                if len(post_roll) >= EVENT_POSTROLL_SEGMENTS:
                    break
                if monotonic() >= deadline:
                    raise PipelineError(
                        "Timed out waiting for 10 completed post-trigger segments"
                    )
                sleep(EVENT_SEGMENT_POLL_SECONDS)

            concat_inputs = copied_pre_roll + post_roll
            if not concat_inputs:
                raise PipelineError("No completed segments were available to concatenate")

            concat_list = event_dir / "concat.txt"
            output_path = event_dir / "video.mp4"
            _write_ffmpeg_concat_list(concat_list, concat_inputs)
            _concat_segments(concat_list, output_path)
        except Exception as exc:
            with self._lock:
                self._last_event_error = str(exc)
        finally:
            with self._lock:
                self._event_recording_active = False
                self._event_thread = None
                self._prune_old_segments()

    def _create_peer_branch(
        self,
        gst: Any,
        peer_id: str,
        *,
        video_pt: int = 96,
        audio_pt: int | None = 97,
    ) -> PeerSession:
        if self._pipeline is None:
            raise PipelineError("GStreamer pipeline is not running")

        video_tee = self._pipeline.get_by_name("encoded")
        if video_tee is None:
            raise PipelineError("GStreamer pipeline does not contain encoded tee")

        audio_tee = self._pipeline.get_by_name("audio")
        if audio_tee is None:
            raise PipelineError("GStreamer pipeline does not contain audio tee")

        safe_id = _safe_element_name(peer_id)
        video_queue = _make_element(gst, "queue", f"video_queue_{safe_id}")
        video_queue.set_property("leaky", 2)  # downstream
        video_queue.set_property("max-size-buffers", 4)
        video_parse = _make_element(gst, "h264parse", f"h264parse_{safe_id}")
        video_pay = _make_element(gst, "rtph264pay", f"rtph264pay_{safe_id}")
        video_parse.set_property("config-interval", 1)
        webrtc = _make_element(gst, "webrtcbin", f"webrtc_{safe_id}")
        audio_queue = None
        opus = None
        audio_pay = None
        if audio_pt is not None:
            audio_queue = _make_element(gst, "queue", f"audio_queue_{safe_id}")
            opus = _make_element(gst, "opusenc", f"opusenc_{safe_id}")
            audio_pay = _make_element(gst, "rtpopuspay", f"rtpopuspay_{safe_id}")
        stun_server = os.environ.get(STUN_SERVER_ENV, "").strip()
        if stun_server:
            webrtc.set_property("stun-server", stun_server)
        try:
            webrtc.set_property("bundle-policy", gst.WebRTCBundlePolicy.MAX_BUNDLE)
        except Exception:
            pass
        video_pay.set_property("config-interval", 1)
        video_pay.set_property("pt", video_pt)
        try:
            video_pay.set_property("aggregate-mode", "zero-latency")
        except Exception:
            pass
        if audio_pt is not None:
            audio_pay.set_property("pt", audio_pt)

        elements = [video_queue, video_parse, video_pay, webrtc]
        if audio_queue is not None and opus is not None and audio_pay is not None:
            elements = [
                video_queue,
                video_parse,
                video_pay,
                audio_queue,
                opus,
                audio_pay,
                webrtc,
            ]
        session = PeerSession(
            peer_id=peer_id,
            safe_id=safe_id,
            elements=elements,
            video_tee_src_pad=None,
            video_webrtc_sink_pad=None,
            audio_tee_src_pad=None,
            audio_webrtc_sink_pad=None,
            webrtc=webrtc,
        )

        try:
            for element in elements:
                self._pipeline.add(element)

            video_tee_src_pad = _request_pad(video_tee, "src_%u")
            if video_tee_src_pad is None:
                raise PipelineError("Failed to request tee source pad for WebRTC peer")
            session.video_tee_src_pad = video_tee_src_pad

            video_queue_sink_pad = video_queue.get_static_pad("sink")
            if video_queue_sink_pad is None:
                raise PipelineError("Video queue element has no sink pad")
            if not _pad_link_ok(video_tee_src_pad.link(video_queue_sink_pad)):
                raise PipelineError("Failed to link encoded tee to peer queue")
            session.video_h264_probe_id = _attach_h264_buffer_probe(
                video_queue_sink_pad,
                session,
            )

            if not video_queue.link(video_parse):
                raise PipelineError("Failed to link peer video queue to H.264 parser")
            if not video_parse.link(video_pay):
                raise PipelineError("Failed to link peer H.264 parser to RTP payloader")

            video_pay_src_pad = video_pay.get_static_pad("src")
            if video_pay_src_pad is None:
                raise PipelineError("Video RTP payloader has no source pad")
            session.video_probe_id = _attach_rtp_packet_probe(
                video_pay_src_pad,
                session,
            )
            video_webrtc_sink_pad = _request_pad(
                webrtc,
                "sink_%u",
                caps=_rtp_caps(
                    gst,
                    f"media=video,encoding-name=H264,payload={video_pt},clock-rate=90000",
                ),
            )
            if video_webrtc_sink_pad is None:
                raise PipelineError(
                    _webrtc_sink_pad_error(
                        webrtc,
                        "video",
                        gst,
                    )
                )
            session.video_webrtc_sink_pad = video_webrtc_sink_pad
            if not _pad_link_ok(video_pay_src_pad.link(video_webrtc_sink_pad)):
                raise PipelineError("Failed to link video RTP payloader to webrtcbin")

            if (
                audio_pt is not None
                and audio_queue is not None
                and opus is not None
                and audio_pay is not None
            ):
                audio_tee_src_pad = _request_pad(audio_tee, "src_%u")
                if audio_tee_src_pad is None:
                    raise PipelineError(
                        "Failed to request audio tee source pad for WebRTC peer"
                    )
                session.audio_tee_src_pad = audio_tee_src_pad

                audio_queue_sink_pad = audio_queue.get_static_pad("sink")
                if audio_queue_sink_pad is None:
                    raise PipelineError("Audio queue element has no sink pad")
                if not _pad_link_ok(audio_tee_src_pad.link(audio_queue_sink_pad)):
                    raise PipelineError("Failed to link audio tee to peer queue")

                if not audio_queue.link(opus):
                    raise PipelineError("Failed to link peer audio queue to Opus encoder")
                if not opus.link(audio_pay):
                    raise PipelineError("Failed to link Opus encoder to RTP payloader")

                audio_pay_src_pad = audio_pay.get_static_pad("src")
                if audio_pay_src_pad is None:
                    raise PipelineError("Audio RTP payloader has no source pad")
                audio_webrtc_sink_pad = _request_pad(
                    webrtc,
                    "sink_%u",
                    caps=_rtp_caps(
                        gst,
                        f"media=audio,encoding-name=OPUS,payload={audio_pt},clock-rate=48000",
                    ),
                )
                if audio_webrtc_sink_pad is None:
                    raise PipelineError(
                        _webrtc_sink_pad_error(
                            webrtc,
                            "audio",
                            gst,
                        )
                    )
                session.audio_webrtc_sink_pad = audio_webrtc_sink_pad
                if not _pad_link_ok(audio_pay_src_pad.link(audio_webrtc_sink_pad)):
                    raise PipelineError(
                        "Failed to link audio RTP payloader to webrtcbin"
                    )

            self._attach_peer_state_handlers(session)
            for element in elements:
                element.sync_state_with_parent()
            return session
        except Exception:
            self._cleanup_session(session)
            raise

    def _attach_peer_state_handlers(self, session: PeerSession) -> None:
        for signal_name in (
            "notify::connection-state",
            "notify::ice-connection-state",
        ):
            try:
                session.webrtc.connect(
                    signal_name,
                    self._on_webrtc_state_changed,
                    session.peer_id,
                )
            except Exception:
                continue

    def _on_webrtc_state_changed(
        self,
        element: Any,
        _pspec: Any,
        peer_id: str,
    ) -> None:
        state_names = []
        for property_name in ("connection-state", "ice-connection-state"):
            try:
                state = element.get_property(property_name)
            except Exception:
                continue
            state_names.append(_enum_value_name(state))

        if any(state in {"closed", "failed"} for state in state_names):
            with self._lock:
                self._cleanup_peer(peer_id)

    def _webrtc_video_rtp_packets(self) -> int:
        return sum(session.video_rtp_packets for session in self._peers.values())

    def _webrtc_video_h264_buffers(self) -> int:
        return sum(session.video_h264_buffers for session in self._peers.values())

    def _cleanup_peer(self, peer_id: str) -> None:
        session = self._peers.pop(peer_id, None)
        if session is None:
            return
        self._cleanup_session(session)

    def _cleanup_all_peers(self) -> None:
        for peer_id in list(self._peers):
            self._cleanup_peer(peer_id)

    def _cleanup_session(self, session: PeerSession) -> None:
        pipeline = self._pipeline
        gst = self._gst

        for element in reversed(session.elements):
            if gst is not None:
                try:
                    element.set_state(gst.State.NULL)
                except Exception:
                    pass

        if session.video_h264_probe_id is not None:
            try:
                video_queue = _session_element(session, "video_queue_")
                queue_sink_pad = (
                    video_queue.get_static_pad("sink") if video_queue is not None else None
                )
                if queue_sink_pad is not None:
                    queue_sink_pad.remove_probe(session.video_h264_probe_id)
            except Exception:
                pass

        if session.video_probe_id is not None:
            try:
                video_pay = _session_element(session, "rtph264pay_")
                pay_src_pad = video_pay.get_static_pad("src") if video_pay is not None else None
                if pay_src_pad is not None:
                    pay_src_pad.remove_probe(session.video_probe_id)
            except Exception:
                pass

        if session.video_tee_src_pad is not None:
            try:
                video_queue = _session_element(session, "video_queue_")
                queue_sink_pad = (
                    video_queue.get_static_pad("sink") if video_queue is not None else None
                )
                if queue_sink_pad is not None:
                    session.video_tee_src_pad.unlink(queue_sink_pad)
            except Exception:
                pass

        if session.video_webrtc_sink_pad is not None:
            try:
                video_pay = _session_element(session, "rtph264pay_")
                pay_src_pad = video_pay.get_static_pad("src") if video_pay is not None else None
                if pay_src_pad is not None:
                    pay_src_pad.unlink(session.video_webrtc_sink_pad)
            except Exception:
                pass

        if session.audio_tee_src_pad is not None:
            try:
                audio_queue = _session_element(session, "audio_queue_")
                queue_sink_pad = (
                    audio_queue.get_static_pad("sink") if audio_queue is not None else None
                )
                if queue_sink_pad is not None:
                    session.audio_tee_src_pad.unlink(queue_sink_pad)
            except Exception:
                pass

        if session.audio_webrtc_sink_pad is not None:
            try:
                audio_pay = _session_element(session, "rtpopuspay_")
                pay_src_pad = audio_pay.get_static_pad("src") if audio_pay is not None else None
                if pay_src_pad is not None:
                    pay_src_pad.unlink(session.audio_webrtc_sink_pad)
            except Exception:
                pass

        if session.video_webrtc_sink_pad is not None:
            try:
                session.webrtc.release_request_pad(session.video_webrtc_sink_pad)
            except Exception:
                pass

        if session.audio_webrtc_sink_pad is not None:
            try:
                session.webrtc.release_request_pad(session.audio_webrtc_sink_pad)
            except Exception:
                pass

        video_tee = pipeline.get_by_name("encoded") if pipeline is not None else None
        if video_tee is not None and session.video_tee_src_pad is not None:
            try:
                video_tee.release_request_pad(session.video_tee_src_pad)
            except Exception:
                pass

        audio_tee = pipeline.get_by_name("audio") if pipeline is not None else None
        if audio_tee is not None and session.audio_tee_src_pad is not None:
            try:
                audio_tee.release_request_pad(session.audio_tee_src_pad)
            except Exception:
                pass

        if pipeline is not None:
            for element in reversed(session.elements):
                try:
                    pipeline.remove(element)
                except Exception:
                    pass

    def _wait_for_answer_ice_complete(self, webrtc: Any) -> None:
        complete = Event()

        def on_ice_gathering_state_changed(element: Any, _pspec: Any) -> None:
            try:
                state = element.get_property("ice-gathering-state")
            except Exception:
                return
            if _enum_value_name(state) == "complete":
                complete.set()

        try:
            webrtc.connect(
                "notify::ice-gathering-state",
                on_ice_gathering_state_changed,
            )
        except Exception as exc:
            raise PipelineError(
                f"Cannot observe GStreamer ICE gathering completion: {exc}"
            ) from exc

        on_ice_gathering_state_changed(webrtc, None)
        if complete.wait(ANSWER_ICE_TIMEOUT_NS / 1_000_000_000):
            return

        raise PipelineError("Timed out waiting for GStreamer ICE gathering to complete")

    def _local_description_sdp_text(self, webrtc: Any, fallback: Any) -> str:
        try:
            local_description = webrtc.get_property("local-description")
        except Exception:
            local_description = None

        description = local_description or fallback
        return description.sdp.as_text()

    def _session_description_from_sdp(
        self,
        gst_sdp: Any,
        gst_webrtc: Any,
        sdp_type: Any,
        sdp_text: str,
    ) -> Any:
        result, message = gst_sdp.SDPMessage.new()
        if result != gst_sdp.SDPResult.OK:
            raise PipelineError(f"Failed to allocate SDP message: {result}")

        parse_result = gst_sdp.sdp_message_parse_buffer(
            sdp_text.encode("utf-8"),
            message,
        )
        if parse_result != gst_sdp.SDPResult.OK:
            raise PipelineError(f"Failed to parse browser SDP offer: {parse_result}")

        return gst_webrtc.WebRTCSessionDescription.new(sdp_type, message)


def _session_element(session: PeerSession, name_prefix: str) -> Any | None:
    for element in session.elements:
        element_name = getattr(element, "get_name", lambda: None)()
        if element_name is not None and str(element_name).startswith(name_prefix):
            return element
    return None


def _payload_types_from_offer(offer_sdp: str) -> tuple[int, int | None]:
    video_pt = 96
    audio_pt: int | None = None
    for line in offer_sdp.splitlines():
        stripped = line.strip()
        if not stripped.startswith("a=rtpmap:"):
            continue
        payload_info = stripped.removeprefix("a=rtpmap:").split()
        if len(payload_info) < 2:
            continue
        try:
            payload_type = int(payload_info[0])
        except ValueError:
            continue
        codec = payload_info[1].split("/")[0].upper()
        if codec == "H264":
            video_pt = payload_type
        elif codec == "OPUS":
            audio_pt = payload_type
    return video_pt, audio_pt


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


def _read_temperature_c() -> float | None:
    temperature_path = Path("/sys/class/thermal/thermal_zone0/temp")
    try:
        raw_value = temperature_path.read_text(encoding="utf-8").strip()
    except (FileNotFoundError, OSError):
        return None

    try:
        return int(raw_value) / 1000
    except ValueError:
        return None


def _completed_segment_files(segment_dir: Path) -> list[Path]:
    segments = _segment_files_by_mtime(segment_dir)
    if len(segments) <= 1:
        return []
    return segments[:-1]


def _segment_files_by_mtime(segment_dir: Path) -> list[Path]:
    if not segment_dir.exists():
        return []
    segments = [path for path in segment_dir.glob("*.mp4") if path.is_file()]
    segments.sort(key=lambda path: path.stat().st_mtime_ns)
    return segments


def _clear_segment_ring() -> None:
    if not SEGMENTS_DIR.exists():
        return
    for path in SEGMENTS_DIR.glob("*.mp4"):
        try:
            path.unlink()
        except OSError:
            continue


def _newest_completed_segment_files(segment_dir: Path, count: int) -> list[Path]:
    if count <= 0:
        return []
    return _completed_segment_files(segment_dir)[-count:]


def _newest_completed_segment_index(
    segment_dir: Path,
    completed_segments: list[Path] | None = None,
) -> int:
    segment_files = (
        completed_segments
        if completed_segments is not None
        else _completed_segment_files(segment_dir)
    )
    if not segment_files:
        return -1
    return _segment_index(segment_files[-1]) or -1


def _newest_segment_file_index(segment_files: list[Path]) -> int:
    indexes = [
        index
        for index in (_segment_index(path) for path in segment_files)
        if index is not None
    ]
    return max(indexes, default=-1)


def _segment_files(segment_dir: Path) -> list[Path]:
    if not segment_dir.exists():
        return []
    return sorted(
        (path for path in segment_dir.glob("*.mp4") if path.is_file()),
        key=_segment_sort_key,
    )


def _segment_sort_key(path: Path) -> tuple[int, int, str]:
    index = _segment_index(path)
    if index is not None:
        return (0, index, path.name)
    try:
        mtime_ns = path.stat().st_mtime_ns
    except OSError:
        mtime_ns = 0
    return (1, mtime_ns, path.name)


def _segment_index(path: Path) -> int | None:
    if path.stem.isdecimal():
        return int(path.stem)
    return None


def _newest_segment_index(segment_dir: Path) -> int:
    indexes = [
        index
        for index in (_segment_index(path) for path in _segment_files(segment_dir))
        if index is not None
    ]
    return max(indexes, default=-1)


def _copy_segment(source: Path, destination_dir: Path) -> Path:
    destination_dir.mkdir(parents=True, exist_ok=True)
    destination = destination_dir / source.name
    return Path(shutil.copy2(source, destination))


def _faststart_remux_inplace(path: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None or not path.is_file():
        return

    temp_path = path.with_suffix(".faststart.mp4")
    result = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(path),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(temp_path),
        ],
        capture_output=True,
        check=False,
        text=True,
    )
    if result.returncode != 0:
        temp_path.unlink(missing_ok=True)
        return

    temp_path.replace(path)


def _write_ffmpeg_concat_list(list_path: Path, segment_paths: list[Path]) -> None:
    list_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"file '{_ffmpeg_concat_path(path)}'" for path in segment_paths]
    list_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _ffmpeg_concat_path(path: Path) -> str:
    return str(path.resolve()).replace("'", "'\\''")


def _concat_segments(list_path: Path, output_path: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise PipelineError("ffmpeg is unavailable; cannot concatenate event segments")

    result = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_path),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(output_path),
        ],
        capture_output=True,
        check=False,
        text=True,
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or f"ffmpeg exited with {result.returncode}"
        raise PipelineError(f"Failed to concatenate event segments: {detail}")


def _unique_event_dir(events_dir: Path, timestamp: str) -> Path:
    event_dir = events_dir / timestamp
    if not event_dir.exists():
        return event_dir

    suffix = 1
    while True:
        candidate = events_dir / f"{timestamp}-{suffix}"
        if not candidate.exists():
            return candidate
        suffix += 1


def _make_element(gst: Any, factory_name: str, element_name: str) -> Any:
    element = gst.ElementFactory.make(factory_name, element_name)
    if element is None:
        raise PipelineError(f"Failed to create GStreamer element {factory_name}")
    return element


def _webrtc_prerequisite_hint(gst: Any) -> str | None:
    missing: list[str] = []
    for factory_name in ("nicesrc", "dtlsenc", "srtpenc"):
        if gst.ElementFactory.find(factory_name) is None:
            missing.append(factory_name)

    if not missing:
        return None

    packages = []
    if "nicesrc" in missing:
        packages.append("gstreamer1.0-nice")
    if missing:
        packages.append("gstreamer1.0-plugins-bad")

    package_hint = ", ".join(dict.fromkeys(packages))
    return (
        f"Missing GStreamer WebRTC elements ({', '.join(missing)}); "
        f"install {package_hint}"
    )


def _webrtc_sink_pad_error(webrtc: Any, media: str, gst: Any) -> str:
    message = (
        f"Failed to request webrtcbin {media} sink pad; "
        f"available pad templates: {_pad_template_names(webrtc)}"
    )
    hint = _webrtc_prerequisite_hint(gst)
    if hint is not None:
        return f"{hint}. {message}"
    return message


def _request_pad(element: Any, template: str, caps: Any | None = None) -> Any | None:
    request_pad_simple = getattr(element, "request_pad_simple", None)
    if request_pad_simple is not None and caps is None:
        pad = request_pad_simple(template)
        if pad is not None:
            return pad

    get_request_pad = getattr(element, "get_request_pad", None)
    if get_request_pad is not None and caps is None:
        pad = get_request_pad(template)
        if pad is not None:
            return pad

    get_pad_template = getattr(element, "get_pad_template", None)
    request_pad = getattr(element, "request_pad", None)
    if get_pad_template is not None and request_pad is not None:
        pad_template = get_pad_template(template)
        if pad_template is not None:
            try:
                pad = request_pad(pad_template, None, caps)
            except TypeError:
                pad = request_pad(pad_template, None)
            if pad is not None:
                return pad

    return None


def _fmtp_profile_level_from_offer(offer_sdp: str) -> str | None:
    in_video = False
    for line in offer_sdp.splitlines():
        stripped = line.strip()
        if stripped.startswith("m="):
            in_video = stripped.startswith("m=video")
            continue
        if not in_video or not stripped.startswith("a=fmtp:"):
            continue
        for field in stripped.removeprefix("a=fmtp:").split(" ", 1)[-1].split(";"):
            if field.startswith("profile-level-id="):
                return field.split("=", 1)[1]
    return None


def _ensure_h264_profile_level_in_answer(answer_sdp: str, offer_sdp: str) -> str:
    profile_level = _fmtp_profile_level_from_offer(offer_sdp) or "42e01f"
    in_video = False
    out: list[str] = []
    for line in answer_sdp.splitlines():
        stripped = line.strip()
        if stripped.startswith("m="):
            in_video = stripped.startswith("m=video")
            out.append(line)
            continue
        if (
            in_video
            and stripped.startswith("a=fmtp:")
            and "profile-level-id" not in stripped
        ):
            out.append(f"{stripped};profile-level-id={profile_level}")
            continue
        out.append(line)
    return "\r\n".join(out) + "\r\n"


def _attach_h264_buffer_probe(pad: Any, session: PeerSession) -> int | None:
    import gi

    gi.require_version("Gst", "1.0")
    from gi.repository import Gst

    def on_buffer(_pad: Any, _info: Any) -> Any:
        session.video_h264_buffers += 1
        return Gst.PadProbeReturn.OK

    return pad.add_probe(Gst.PadProbeType.BUFFER, on_buffer)


def _attach_rtp_packet_probe(pad: Any, session: PeerSession) -> int | None:
    import gi

    gi.require_version("Gst", "1.0")
    from gi.repository import Gst

    def on_buffer(_pad: Any, _info: Any) -> Any:
        session.video_rtp_packets += 1
        return Gst.PadProbeReturn.OK

    return pad.add_probe(Gst.PadProbeType.BUFFER, on_buffer)


def _rtp_caps(gst: Any, caps_fields: str) -> Any:
    return gst.Caps.from_string(f"application/x-rtp,{caps_fields}")


def _pad_template_names(element: Any) -> str:
    factory = getattr(element, "get_factory", lambda: None)()
    if factory is None:
        return "unknown"

    get_static_pad_templates = getattr(factory, "get_static_pad_templates", None)
    if get_static_pad_templates is None:
        return "unknown"

    names: list[str] = []
    try:
        templates = get_static_pad_templates()
    except Exception:
        return "unknown"

    for pad_template in templates:
        name_template = getattr(pad_template, "name_template", None)
        if name_template is None:
            get_name_template = getattr(pad_template, "get_name_template", None)
            if get_name_template is not None:
                try:
                    name_template = get_name_template()
                except Exception:
                    name_template = None
        if name_template is not None:
            names.append(str(name_template))

    return ", ".join(names) if names else "none"


def _pad_link_ok(result: Any) -> bool:
    value_nick = getattr(result, "value_nick", None)
    if value_nick is not None:
        return str(value_nick) == "ok"
    name = getattr(result, "name", None)
    if name is not None:
        return str(name).lower().endswith("ok")
    return result == 0


def _safe_element_name(peer_id: str) -> str:
    safe_prefix = re.sub(r"[^A-Za-z0-9_]", "_", peer_id).strip("_") or "peer"
    digest = sha1(peer_id.encode("utf-8")).hexdigest()[:10]
    return f"{safe_prefix[:32]}_{digest}"


def _enum_value_name(value: Any) -> str:
    value_nick = getattr(value, "value_nick", None)
    if value_nick is not None:
        return str(value_nick)
    name = getattr(value, "name", None)
    if name is not None:
        return str(name).lower()
    return str(value).lower()
