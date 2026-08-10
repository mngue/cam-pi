from __future__ import annotations

from pathlib import Path
import signal
import subprocess

import prctl
from picamera2.outputs import FfmpegOutput

from catcam.camera.audio import AUDIO_SYNC_SECONDS, _write_pcm_wav, resolve_audio_device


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
    device = resolve_audio_device() if include_audio else None
    if device is not None:
        return AlsaFfmpegOutput(
            filepath,
            audio=True,
            audio_device=device,
            audio_sync=AUDIO_SYNC_SECONDS,
        )
    return FfmpegOutput(filepath)


def _finalize_mp4(filepath: str, pcm: bytes = b""):
    """Rewrite the recording so playback can start before the whole file lands.

    FFmpeg writes the moov atom (the frame index) after the media data by
    default, so a player has to fetch the entire file before it can decode a
    single frame. `+faststart` moves moov to the front. When there is pre-roll
    audio to mux we fold both into one pass; otherwise we remux in place.

    This runs as a separate `subprocess.run` rather than as a flag on the live
    recording command because `+faststart` rewrites the file when FFmpeg exits,
    and picamera2 may terminate that process mid-rewrite.
    """
    video_path = Path(filepath)
    output_path = video_path.with_suffix(".faststart.mp4")
    audio_path = video_path.with_suffix(".audio.wav")
    audio_input: list[str] = []
    # Without pre-roll PCM the file may already carry live ALSA audio, so copy
    # every stream through rather than re-encoding or dropping it.
    codec_args = ["-c:v", "copy", "-c:a", "aac", "-shortest"] if pcm else ["-c", "copy"]

    try:
        if pcm:
            _write_pcm_wav(audio_path, pcm)
            audio_input = ["-i", str(audio_path)]

        subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "warning",
                "-y",
                "-i",
                str(video_path),
            ]
            + audio_input
            + codec_args
            + ["-movflags", "+faststart", str(output_path)],
            check=True,
        )
        output_path.replace(video_path)
    finally:
        try:
            audio_path.unlink()
        except FileNotFoundError:
            pass
        try:
            output_path.unlink()
        except FileNotFoundError:
            pass
