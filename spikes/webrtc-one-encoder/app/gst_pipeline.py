from dataclasses import dataclass
from hashlib import sha1
import os
from pathlib import Path
import re
from threading import Event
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
ANSWER_ICE_TIMEOUT_NS = 3_000_000_000
DEFAULT_AUDIO_DEVICE = "hw:3,0"
AUDIO_DEVICE_ENV = "CAT_CAM_SPIKE_AUDIO_DEVICE"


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
            self._cleanup_all_peers()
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
                "viewer_count": len(self._peers),
                "pipeline_state": self._pipeline_state,
                "recording_segments": self._recording_segment_count(),
            }
            if self._error is not None:
                data["error"] = self._error
            return data

    def create_answer(self, peer_id: str, offer_sdp: str) -> dict:
        with self._lock:
            self.start()
            if not self._running or self._pipeline is None:
                message = self._error or "GStreamer pipeline is not running"
                raise PipelineError(message)

            try:
                import gi

                gi.require_version("Gst", "1.0")
                gi.require_version("GstSdp", "1.0")
                gi.require_version("GstWebRTC", "1.0")
                from gi.repository import Gst, GstSdp, GstWebRTC
            except (ImportError, ValueError) as exc:
                message = f"GStreamer WebRTC bindings are unavailable: {exc}"
                self._pipeline_state = "error"
                self._error = message
                raise PipelineError(message) from exc

            self._cleanup_peer(peer_id)
            session = self._create_peer_branch(Gst, peer_id)
            self._peers[peer_id] = session

            try:
                offer = self._session_description_from_sdp(
                    GstSdp,
                    GstWebRTC,
                    GstWebRTC.WebRTCSDPType.OFFER,
                    offer_sdp,
                )

                remote_promise = Gst.Promise.new()
                session.webrtc.emit("set-remote-description", offer, remote_promise)
                remote_promise.wait()

                answer_promise = Gst.Promise.new()
                session.webrtc.emit("create-answer", None, answer_promise)
                answer_promise.wait()
                reply = answer_promise.get_reply()
                answer = reply.get_value("answer") if reply is not None else None
                if answer is None:
                    raise PipelineError("GStreamer did not produce a WebRTC answer")

                local_promise = Gst.Promise.new()
                session.webrtc.emit("set-local-description", answer, local_promise)
                local_promise.wait()
                self._wait_for_answer_ice_complete(session.webrtc)
                return {
                    "sdp": self._local_description_sdp_text(session.webrtc, answer),
                    "type": "answer",
                }
            except Exception:
                self._cleanup_peer(peer_id)
                raise

    def disconnect_peer(self, peer_id: str) -> dict:
        with self._lock:
            self._cleanup_peer(peer_id)
            return self.metrics()

    def _pipeline_description(self) -> str:
        location = _gst_string(str(SEGMENT_PATTERN))
        audio_device = _gst_string(os.environ.get(AUDIO_DEVICE_ENV, DEFAULT_AUDIO_DEVICE))
        return (
            "libcamerasrc name=camera_source "
            f"! video/x-raw,width={WIDTH},height={HEIGHT},framerate={FRAMERATE}/1 "
            "! v4l2h264enc "
            "! h264parse config-interval=1 "
            "! tee name=encoded "
            "encoded. ! queue "
            f"! splitmuxsink max-size-time={SEGMENT_MAX_SIZE_TIME_NS} "
            f"location={location} "
            f"alsasrc device={audio_device} "
            "! audio/x-raw,rate=48000,channels=1 "
            "! audioconvert "
            "! audioresample "
            "! tee name=audio allow-not-linked=true"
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
        self._cleanup_all_peers()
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

    def _create_peer_branch(self, gst: Any, peer_id: str) -> PeerSession:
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
        video_pay = _make_element(gst, "rtph264pay", f"rtph264pay_{safe_id}")
        audio_queue = _make_element(gst, "queue", f"audio_queue_{safe_id}")
        opus = _make_element(gst, "opusenc", f"opusenc_{safe_id}")
        audio_pay = _make_element(gst, "rtpopuspay", f"rtpopuspay_{safe_id}")
        webrtc = _make_element(gst, "webrtcbin", f"webrtc_{safe_id}")
        video_pay.set_property("config-interval", 1)
        video_pay.set_property("pt", 96)
        audio_pay.set_property("pt", 97)

        elements = [video_queue, video_pay, audio_queue, opus, audio_pay, webrtc]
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

            if not video_queue.link(video_pay):
                raise PipelineError("Failed to link peer video queue to RTP payloader")

            video_pay_src_pad = video_pay.get_static_pad("src")
            if video_pay_src_pad is None:
                raise PipelineError("Video RTP payloader has no source pad")
            video_webrtc_sink_pad = _request_pad(webrtc, "sink_%u")
            if video_webrtc_sink_pad is None:
                raise PipelineError("Failed to request webrtcbin video sink pad")
            session.video_webrtc_sink_pad = video_webrtc_sink_pad
            if not _pad_link_ok(video_pay_src_pad.link(video_webrtc_sink_pad)):
                raise PipelineError("Failed to link video RTP payloader to webrtcbin")

            audio_tee_src_pad = _request_pad(audio_tee, "src_%u")
            if audio_tee_src_pad is None:
                raise PipelineError("Failed to request audio tee source pad for WebRTC peer")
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
            audio_webrtc_sink_pad = _request_pad(webrtc, "sink_%u")
            if audio_webrtc_sink_pad is None:
                raise PipelineError("Failed to request webrtcbin audio sink pad")
            session.audio_webrtc_sink_pad = audio_webrtc_sink_pad
            if not _pad_link_ok(audio_pay_src_pad.link(audio_webrtc_sink_pad)):
                raise PipelineError("Failed to link audio RTP payloader to webrtcbin")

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

        if any(state in {"closed", "disconnected", "failed"} for state in state_names):
            with self._lock:
                self._cleanup_peer(peer_id)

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

        if session.video_tee_src_pad is not None:
            try:
                queue_sink_pad = session.elements[0].get_static_pad("sink")
                if queue_sink_pad is not None:
                    session.video_tee_src_pad.unlink(queue_sink_pad)
            except Exception:
                pass

        if session.video_webrtc_sink_pad is not None:
            try:
                pay_src_pad = session.elements[1].get_static_pad("src")
                if pay_src_pad is not None:
                    pay_src_pad.unlink(session.video_webrtc_sink_pad)
            except Exception:
                pass

        if session.audio_tee_src_pad is not None:
            try:
                queue_sink_pad = session.elements[2].get_static_pad("sink")
                if queue_sink_pad is not None:
                    session.audio_tee_src_pad.unlink(queue_sink_pad)
            except Exception:
                pass

        if session.audio_webrtc_sink_pad is not None:
            try:
                pay_src_pad = session.elements[4].get_static_pad("src")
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


def _make_element(gst: Any, factory_name: str, element_name: str) -> Any:
    element = gst.ElementFactory.make(factory_name, element_name)
    if element is None:
        raise PipelineError(f"Failed to create GStreamer element {factory_name}")
    return element


def _request_pad(element: Any, template: str) -> Any | None:
    request_pad_simple = getattr(element, "request_pad_simple", None)
    if request_pad_simple is not None:
        return request_pad_simple(template)

    get_request_pad = getattr(element, "get_request_pad", None)
    if get_request_pad is not None:
        return get_request_pad(template)

    return None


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
