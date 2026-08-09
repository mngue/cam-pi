import importlib
import sys
import types

import pytest


def import_outputs_with_fakes(monkeypatch):
    fake_picamera2 = types.ModuleType("picamera2")
    fake_picamera2.Picamera2 = object

    fake_encoders = types.ModuleType("picamera2.encoders")
    fake_encoders.H264Encoder = object

    fake_outputs = types.ModuleType("picamera2.outputs")
    fake_outputs.FfmpegOutput = object
    fake_outputs.CircularOutput2 = object

    fake_prctl = types.ModuleType("prctl")
    fake_prctl.set_pdeathsig = lambda signal: None

    monkeypatch.setitem(sys.modules, "picamera2", fake_picamera2)
    monkeypatch.setitem(sys.modules, "picamera2.encoders", fake_encoders)
    monkeypatch.setitem(sys.modules, "picamera2.outputs", fake_outputs)
    monkeypatch.setitem(sys.modules, "prctl", fake_prctl)
    for module_name in (
        "catcam.camera.service",
        "catcam.camera.outputs",
        "catcam.camera.audio",
        "catcam.camera.hardware",
        "catcam.camera",
    ):
        sys.modules.pop(module_name, None)
    return importlib.import_module("catcam.camera.outputs")


@pytest.fixture
def outputs(monkeypatch):
    module = import_outputs_with_fakes(monkeypatch)
    monkeypatch.setattr(module, "_write_pcm_wav", lambda path, pcm: path.write_bytes(b"wav"))
    return module


def record_ffmpeg_runs(monkeypatch, outputs):
    """Capture ffmpeg argv lists, creating the output file each run."""
    runs = []

    def fake_run(command, **kwargs):
        runs.append(command)
        # ffmpeg's output path is the last argument; create it so replace() works.
        open(command[-1], "wb").write(b"mp4")
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(outputs.subprocess, "run", fake_run)
    return runs


def test_audio_mux_writes_moov_at_front(tmp_path, monkeypatch, outputs):
    runs = record_ffmpeg_runs(monkeypatch, outputs)
    video = tmp_path / "video.mp4"
    video.write_bytes(b"original")

    outputs._finalize_mp4(str(video), b"pcm-bytes")

    assert len(runs) == 1, "audio mux and faststart should share a single ffmpeg pass"
    command = runs[0]
    assert "-movflags" in command
    assert command[command.index("-movflags") + 1] == "+faststart"
    assert "aac" in command, "audio should still be encoded"


def test_recording_without_audio_still_gets_moov_at_front(tmp_path, monkeypatch, outputs):
    runs = record_ffmpeg_runs(monkeypatch, outputs)
    video = tmp_path / "video.mp4"
    video.write_bytes(b"original")

    outputs._finalize_mp4(str(video), b"")

    assert len(runs) == 1, "a faststart remux must run even when there is no audio"
    command = runs[0]
    assert "-movflags" in command
    assert command[command.index("-movflags") + 1] == "+faststart"


def test_finalize_replaces_original_file(tmp_path, monkeypatch, outputs):
    record_ffmpeg_runs(monkeypatch, outputs)
    video = tmp_path / "video.mp4"
    video.write_bytes(b"original")

    outputs._finalize_mp4(str(video), b"")

    assert video.read_bytes() == b"mp4"
    leftovers = [p.name for p in tmp_path.iterdir() if p.name != "video.mp4"]
    assert leftovers == [], f"temporary files left behind: {leftovers}"


def test_finalize_keeps_original_when_ffmpeg_fails(tmp_path, monkeypatch, outputs):
    def failing_run(command, **kwargs):
        raise outputs.subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(outputs.subprocess, "run", failing_run)
    video = tmp_path / "video.mp4"
    video.write_bytes(b"original")

    with pytest.raises(outputs.subprocess.CalledProcessError):
        outputs._finalize_mp4(str(video), b"")

    assert video.read_bytes() == b"original", "a failed remux must not destroy the recording"
