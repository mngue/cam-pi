from __future__ import annotations

from pathlib import Path
import signal
import subprocess

import prctl
from picamera2.outputs import FfmpegOutput

from catcam.camera.audio import AUDIO_DEVICE, AUDIO_SYNC_SECONDS, _alsa_device_exists, _write_pcm_wav


class AlsaFfmpegOutput(FfmpegOutput):
    """FfmpegOutput that uses ALSA instead of PulseAudio for audio capture."""

    def start(self):
        audio_input = [
            "-itsoffset",
            str(self.audio_sync),
            "-f",
            "alsa",
            "-sample_rate",
            str(self.audio_samplerate),
            "-channels",
            "1",
            "-thread_queue_size",
            "1024",
            "-i",
            self.audio_device,
        ]
        video_input = [
            "-use_wallclock_as_timestamps",
            "1",
            "-thread_queue_size",
            "64",
            "-i",
            "-",
        ]
        audio_codec = ["-b:a", str(self.audio_bitrate), "-c:a", self.audio_codec]
        command = (
            ["ffmpeg", "-loglevel", "warning", "-y"]
            + audio_input
            + video_input
            + audio_codec
            + ["-c:v", "copy"]
            + self.output_filename.split()
        )
        self.ffmpeg = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            preexec_fn=lambda: prctl.set_pdeathsig(signal.SIGKILL),
        )
        # Skip FfmpegOutput.start() which would overwrite self.ffmpeg,
        # but call its parent to set recording state
        self.recording = True


def _create_recording_output(filepath: str, include_audio: bool = True):
    if include_audio and _alsa_device_exists(AUDIO_DEVICE):
        return AlsaFfmpegOutput(
            filepath,
            audio=True,
            audio_device=AUDIO_DEVICE,
            audio_sync=AUDIO_SYNC_SECONDS,
        )
    return FfmpegOutput(filepath)


def _mux_audio_into_mp4(filepath: str, pcm: bytes):
    if not pcm:
        return

    video_path = Path(filepath)
    audio_path = video_path.with_suffix(".audio.wav")
    muxed_path = video_path.with_suffix(".with_audio.mp4")
    try:
        _write_pcm_wav(audio_path, pcm)
        subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "warning",
                "-y",
                "-i",
                str(video_path),
                "-i",
                str(audio_path),
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-shortest",
                str(muxed_path),
            ],
            check=True,
        )
        muxed_path.replace(video_path)
    finally:
        try:
            audio_path.unlink()
        except FileNotFoundError:
            pass
        try:
            muxed_path.unlink()
        except FileNotFoundError:
            pass
