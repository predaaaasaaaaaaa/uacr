"""Narration governor — turns the lossless event stream into calm speech.

Policy 'digest' (default):
  - run.started       → nothing (the PTT stop earcon already acknowledged)
  - tool.started      → spoken only if nothing was voiced for quiet_seconds
  - message.delta     → buffered, never spoken (finals carry the answer)
  - approval.request  → always spoken, immediately
  - run.completed     → final text spoken (markdown-stripped, capped)
  - run.failed        → short spoken error
Policy 'verbose' voices every tool event; 'silent' voices nothing.
"""

from __future__ import annotations

import logging
import time
from typing import Dict

from uacr.tts import Speaker, speakable

logger = logging.getLogger("uacr.narration")


class NarrationGovernor:
    def __init__(self, cfg: dict, speaker: Speaker):
        self.policy = cfg.get("policy", "digest")
        self.quiet_seconds = cfg.get("quiet_seconds", 20)
        self.max_spoken_chars = cfg.get("max_spoken_chars", 900)
        self.speaker = speaker
        self._last_voiced: Dict[str, float] = {}  # turn -> monotonic ts

    def _mark(self, turn: str) -> None:
        self._last_voiced[turn] = time.monotonic()

    def _quiet_enough(self, turn: str) -> bool:
        return (time.monotonic() - self._last_voiced.get(turn, 0.0)) >= self.quiet_seconds

    async def handle(self, evt: dict) -> None:
        if self.policy == "silent":
            return
        etype = evt.get("type", "")
        data = evt.get("data", {})
        turn = evt.get("turn", "-")
        agent = evt.get("source", "the agent")

        if etype == "agent.tool.started":
            if self.policy == "verbose" or self._quiet_enough(turn):
                tool = data.get("tool") or "a tool"
                await self.speaker.say(f"Still working — running {tool}.")
                self._mark(turn)

        elif etype == "agent.approval.request":
            summary = data.get("summary") or "an action"
            await self.speaker.say(
                f"{agent} asks permission to run {speakable(summary, 200)}. "
                f"Say approve or deny."
            )
            self._mark(turn)

        elif etype == "agent.run.completed":
            text = data.get("text") or "Done, but I received no answer text."
            await self.speaker.say(speakable(text, self.max_spoken_chars))
            self._mark(turn)
            self._last_voiced.pop(turn, None)

        elif etype == "agent.run.failed":
            err = speakable(str(data.get("error") or "unknown error"), 200)
            await self.speaker.say(f"{agent} failed: {err}")
            self._last_voiced.pop(turn, None)

        elif etype == "agent.run.cancelled":
            await self.speaker.say("Stopped.")
            self._last_voiced.pop(turn, None)

        elif etype == "adapter.status" and data.get("state") == "unavailable":
            detail = data.get("detail", "")
            if data.get("announce"):
                await self.speaker.say(
                    f"{evt.get('source')} is unreachable. {speakable(detail, 200)}"
                )
