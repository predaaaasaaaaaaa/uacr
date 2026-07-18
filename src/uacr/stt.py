"""Speech-to-text via faster-whisper (local, CPU int8 by default).

Model loading and transcription run in a thread executor so the event loop
(hotkey, bus, adapters) never stalls. First use downloads the model
(~150 MB for `base`) into the Hugging Face cache.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Optional, Tuple

import numpy as np

logger = logging.getLogger("uacr.stt")


class STTEngine:
    def __init__(self, model: str = "base", device: str = "cpu",
                 compute_type: str = "int8", language: str = "en"):
        self.model_name = model
        self.device = device
        self.compute_type = compute_type
        self.language = language or None
        self._model = None
        self._lock = threading.Lock()

    def _ensure_model(self):
        with self._lock:
            if self._model is None:
                from faster_whisper import WhisperModel

                logger.info(
                    "loading faster-whisper %s (%s/%s)…",
                    self.model_name, self.device, self.compute_type,
                )
                self._model = WhisperModel(
                    self.model_name, device=self.device, compute_type=self.compute_type
                )
                logger.info("STT model ready")
        return self._model

    async def warmup(self) -> None:
        await asyncio.get_running_loop().run_in_executor(None, self._ensure_model)

    def _transcribe_sync(self, audio: np.ndarray) -> Tuple[str, float]:
        model = self._ensure_model()
        segments, info = model.transcribe(
            audio,
            language=self.language,
            vad_filter=True,
            beam_size=1,
            condition_on_previous_text=False,
        )
        parts, no_speech = [], []
        for seg in segments:
            parts.append(seg.text)
            no_speech.append(getattr(seg, "no_speech_prob", 0.0))
        text = " ".join(p.strip() for p in parts).strip()
        avg_ns = float(sum(no_speech) / len(no_speech)) if no_speech else 1.0
        return text, 1.0 - avg_ns

    async def transcribe(self, audio: np.ndarray) -> Tuple[str, float]:
        """Return (text, confidence). Empty text = no speech detected."""
        if audio.size < 1600:  # <0.1 s of 16 kHz audio
            return "", 0.0
        return await asyncio.get_running_loop().run_in_executor(
            None, self._transcribe_sync, audio.astype(np.float32)
        )
