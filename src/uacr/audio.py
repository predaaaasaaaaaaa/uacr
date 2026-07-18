"""Microphone capture via sounddevice (PortAudio → PipeWire) and earcons.

The stream is opened only while the push-to-talk key is held — the mic is
never hot outside an explicit capture window.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from typing import List, Optional

import numpy as np

logger = logging.getLogger("uacr.audio")


class Recorder:
    def __init__(self, sample_rate: int = 16000, channels: int = 1,
                 device: Optional[str] = None, max_seconds: int = 120):
        self.sample_rate = sample_rate
        self.channels = channels
        self.device = device
        self.max_seconds = max_seconds
        self._stream = None
        self._chunks: List[np.ndarray] = []
        self._started_at = 0.0

    @property
    def recording(self) -> bool:
        return self._stream is not None

    def start(self) -> None:
        if self._stream is not None:
            return
        import sounddevice as sd  # lazy: keeps headless imports safe

        self._chunks = []
        self._started_at = time.monotonic()
        max_frames = self.max_seconds * self.sample_rate

        def _cb(indata, frames, time_info, status):  # noqa: ARG001
            if status:
                logger.debug("capture status: %s", status)
            if sum(len(c) for c in self._chunks) < max_frames:
                self._chunks.append(indata[:, 0].copy())

        self._stream = sd.InputStream(
            samplerate=self.sample_rate,
            channels=self.channels,
            dtype="float32",
            device=self.device,
            callback=_cb,
        )
        self._stream.start()

    def stop(self) -> np.ndarray:
        if self._stream is None:
            return np.zeros(0, dtype=np.float32)
        try:
            self._stream.stop()
            self._stream.close()
        finally:
            self._stream = None
        if not self._chunks:
            return np.zeros(0, dtype=np.float32)
        audio = np.concatenate(self._chunks)
        self._chunks = []
        return audio

    @property
    def duration_ms(self) -> int:
        return int((time.monotonic() - self._started_at) * 1000) if self._started_at else 0


def rms(audio: np.ndarray) -> float:
    if audio.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(audio, dtype=np.float64))))


async def play_earcon(kind: str = "start", sample_rate: int = 24000) -> None:
    """Short sine-blip cues: listening / done / error. Never raises."""
    freqs = {"start": (880, 0.09), "stop": (523, 0.09), "error": (196, 0.25)}
    freq, dur = freqs.get(kind, freqs["start"])

    def _play():
        import sounddevice as sd

        t = np.linspace(0, dur, int(sample_rate * dur), endpoint=False)
        fade = np.minimum(1.0, np.minimum(t / 0.01, (dur - t) / 0.02) / 1.0)
        tone = (0.25 * np.sin(2 * math.pi * freq * t) * fade).astype(np.float32)
        sd.play(tone, samplerate=sample_rate, blocking=True)

    try:
        await asyncio.get_running_loop().run_in_executor(None, _play)
    except Exception as exc:  # noqa: BLE001
        logger.debug("earcon failed: %s", exc)
