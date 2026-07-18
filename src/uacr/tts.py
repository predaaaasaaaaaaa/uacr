"""Text-to-speech with an interruptible playback queue.

Primary engine: edge-tts (network, proven on this machine via Hermes).
Fallback: piper (local, optional — set tts.piper_voice to an .onnx path).
Playback: ffplay subprocess (ffmpeg 6.1 is installed system-wide); killing
the process gives <100 ms barge-in.
"""

from __future__ import annotations

import asyncio
import logging
import re
import tempfile
import uuid
from pathlib import Path
from typing import Awaitable, Callable, Optional

logger = logging.getLogger("uacr.tts")

_SENTENCE_RE = re.compile(r"(?<=[.!?…])\s+")
# Markdown → speakable text, coarse but effective for agent output.
_MD_PATTERNS = [
    (re.compile(r"```.*?```", re.S), " code block omitted. "),
    (re.compile(r"`([^`]*)`"), r"\1"),
    (re.compile(r"\[([^\]]*)\]\([^)]*\)"), r"\1"),
    (re.compile(r"[*_#>|]+"), " "),
    (re.compile(r"https?://\S+"), "a link"),
    (re.compile(r"\s{2,}"), " "),
]


def speakable(text: str, max_chars: int = 900) -> str:
    out = text
    for pat, rep in _MD_PATTERNS:
        out = pat.sub(rep, out)
    out = out.strip()
    if len(out) > max_chars:
        cut = out[:max_chars]
        cut = cut[: cut.rfind(".") + 1] or cut
        out = cut + " … full answer is on the dashboard."
    return out


class Speaker:
    """Serialized, cancellable speech queue. One utterance plays at a time."""

    def __init__(self, cfg: dict,
                 on_state: Optional[Callable[[str, dict], Awaitable[None]]] = None):
        self.engine = cfg.get("engine", "edge")
        self.edge_voice = cfg.get("edge_voice", "en-US-AriaNeural")
        self.piper_voice = cfg.get("piper_voice") or ""
        self.rate = cfg.get("rate", "+0%")
        self._on_state = on_state  # async callback: ("start"|"stop", info)
        self._queue: asyncio.Queue = asyncio.Queue()
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._worker: Optional[asyncio.Task] = None
        self._tmp = Path(tempfile.mkdtemp(prefix="uacr-tts-"))
        self._interrupted = False

    def start(self) -> None:
        self._worker = asyncio.create_task(self._run(), name="tts-worker")

    async def close(self) -> None:
        await self.stop()
        if self._worker:
            self._worker.cancel()

    @property
    def speaking(self) -> bool:
        return self._proc is not None or not self._queue.empty()

    async def say(self, text: str) -> None:
        text = text.strip()
        if text:
            for sentence in _SENTENCE_RE.split(text):
                if sentence.strip():
                    await self._queue.put(sentence.strip())

    async def stop(self) -> None:
        """Barge-in: silence current utterance and flush the queue."""
        self._interrupted = True
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        proc, self._proc = self._proc, None
        if proc and proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass

    async def _synth_edge(self, text: str, path: Path) -> None:
        import edge_tts

        com = edge_tts.Communicate(text, self.edge_voice, rate=self.rate)
        await com.save(str(path))

    async def _synth_piper(self, text: str, path: Path) -> None:
        proc = await asyncio.create_subprocess_exec(
            "piper", "--model", self.piper_voice, "--output_file", str(path),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await proc.communicate(text.encode())
        if proc.returncode != 0:
            raise RuntimeError(f"piper exited {proc.returncode}")

    async def _synth(self, text: str) -> Optional[Path]:
        path = self._tmp / f"{uuid.uuid4().hex}.mp3"
        engines = ["edge", "piper"] if self.engine == "edge" else ["piper", "edge"]
        for eng in engines:
            if eng == "piper" and not self.piper_voice:
                continue
            try:
                if eng == "edge":
                    await self._synth_edge(text, path)
                else:
                    path = path.with_suffix(".wav")
                    await self._synth_piper(text, path)
                return path
            except Exception as exc:  # noqa: BLE001
                logger.warning("TTS engine %s failed (%s); trying fallback", eng, exc)
        return None

    async def _play(self, path: Path) -> None:
        self._proc = await asyncio.create_subprocess_exec(
            "ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", str(path),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            await self._proc.wait()
        finally:
            self._proc = None
            path.unlink(missing_ok=True)

    async def _run(self) -> None:
        while True:
            sentence = await self._queue.get()
            self._interrupted = False
            audio = await self._synth(sentence)
            if audio is None or self._interrupted:
                continue
            if self._on_state:
                await self._on_state("start", {"text": sentence})
            await self._play(audio)
            if self._on_state:
                await self._on_state("stop", {"interrupted": self._interrupted})
