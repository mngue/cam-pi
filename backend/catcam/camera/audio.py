from __future__ import annotations

import logging
from collections import deque
from pathlib import Path
import signal
import subprocess
import threading
import time
from typing import Callable
import wave

import prctl

logger = logging.getLogger(__name__)

AUDIO_SYNC_SECONDS = 0.2
AUDIO_PREROLL_ADVANCE_SECONDS = 1.0
AUDIO_SAMPLE_RATE = 48_000
AUDIO_CHANNELS = 1
AUDIO_SAMPLE_WIDTH_BYTES = 2
AUDIO_AVAILABLE_TTL_SECONDS = 30.0

_audio_available_lock = threading.Lock()
_audio_available_cache: tuple[float, str | None] | None = None


class AudioRingBuffer:
    """Continuously capture raw PCM audio and keep only the most recent window."""

    def __init__(
        self,
        device: str,
        sample_rate: int = AUDIO_SAMPLE_RATE,
        channels: int = AUDIO_CHANNELS,
        sample_width_bytes: int = AUDIO_SAMPLE_WIDTH_BYTES,
    ):
        self.device = device
        self.sample_rate = sample_rate
        self.channels = channels
        self.sample_width_bytes = sample_width_bytes
        self.bytes_per_second = sample_rate * channels * sample_width_bytes
        self._chunks: deque[bytes] = deque()
        self._total_bytes = 0
        self._max_bytes = 0
        self._process: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._running = False

    def start(self, buffer_seconds: float):
        self._max_bytes = max(1, int(buffer_seconds * self.bytes_per_second))
        if self._running:
            with self._lock:
                self._trim_locked()
            return

        command = [
            "arecord",
            "-D",
            self.device,
            "-f",
            "S16_LE",
            "-c",
            str(self.channels),
            "-r",
            str(self.sample_rate),
            "-t",
            "raw",
        ]
        self._process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            preexec_fn=lambda: prctl.set_pdeathsig(signal.SIGKILL),
        )
        self._running = True
        self._thread = threading.Thread(target=self._read_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        process = self._process
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        if self._thread is not None:
            self._thread.join(timeout=2)
        self._process = None
        self._thread = None
        with self._lock:
            self._chunks.clear()
            self._total_bytes = 0

    def snapshot(self, seconds: float) -> bytes:
        target_bytes = max(0, int(seconds * self.bytes_per_second))
        with self._lock:
            data = b"".join(self._chunks)
        if target_bytes <= 0 or len(data) <= target_bytes:
            return data
        return data[-target_bytes:]

    def _read_loop(self):
        assert self._process is not None
        assert self._process.stdout is not None
        while self._running:
            chunk = self._process.stdout.read(4096)
            if not chunk:
                break
            with self._lock:
                self._chunks.append(chunk)
                self._total_bytes += len(chunk)
                self._trim_locked()
        self._running = False

    def _trim_locked(self):
        while self._total_bytes > self._max_bytes and self._chunks:
            chunk = self._chunks.popleft()
            self._total_bytes -= len(chunk)


def _detect_capture_device() -> str | None:
    """Return the first ALSA capture device from `arecord -l`, e.g. 'plughw:1,0'.

    USB audio card numbers depend on probe order, so hardcoding is fragile.
    plughw rather than hw: some mics (a Blue Yeti) only expose stereo, and hw
    refuses the mono both recording paths ask for instead of converting.
    """
    try:
        result = subprocess.run(
            ["arecord", "-l"],
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    for line in result.stdout.splitlines():
        if not line.startswith("card "):
            continue
        try:
            after_card = line.split("card ", 1)[1]
            card = int(after_card.split(":", 1)[0])
            after_device = line.split("device ", 1)[1]
            dev = int(after_device.split(":", 1)[0])
        except (IndexError, ValueError):
            continue
        return f"plughw:{card},{dev}"
    return None


def _cached_audio_device(now: float, probe: Callable[[], str | None]) -> str | None:
    global _audio_available_cache
    with _audio_available_lock:
        if _audio_available_cache is not None:
            checked_at, device = _audio_available_cache
            if now - checked_at < AUDIO_AVAILABLE_TTL_SECONDS:
                return device
        device = probe()
        _audio_available_cache = (now, device)
        return device


def resolve_audio_device() -> str | None:
    """Return the currently-connected ALSA capture device, or None."""
    return _cached_audio_device(time.time(), _detect_capture_device)


def is_audio_available() -> bool:
    return resolve_audio_device() is not None


def _write_pcm_wav(filepath: Path, pcm: bytes):
    with wave.open(str(filepath), "wb") as wav:
        wav.setnchannels(AUDIO_CHANNELS)
        wav.setsampwidth(AUDIO_SAMPLE_WIDTH_BYTES)
        wav.setframerate(AUDIO_SAMPLE_RATE)
        wav.writeframes(pcm)


def _advance_pcm_audio(pcm: bytes, seconds: float) -> bytes:
    """Shift PCM audio earlier by dropping leading samples."""
    bytes_to_drop = max(0, int(seconds * AUDIO_SAMPLE_RATE * AUDIO_CHANNELS * AUDIO_SAMPLE_WIDTH_BYTES))
    if bytes_to_drop <= 0:
        return pcm
    return pcm[bytes_to_drop:]
