"""Transcript → action routing.

Pure function over config + runtime context; the only "intelligence" in
UACR. Keyword-based by design (see docs/05-technology-choices.md — the
local qwen3:8b router is opt-in and out of scope for v1).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, Optional


@dataclass
class RouteContext:
    active_agent: str
    agent_running: Dict[str, bool] = field(default_factory=dict)  # agent -> has live turn
    pending_approval: Optional[str] = None  # agent id with a pending approval


@dataclass
class Decision:
    action: str  # dispatch | interrupt | approve | deny | switch | ignore
    agent: str
    text: str = ""
    reason: str = ""


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", s.lower()).strip()


class Router:
    def __init__(self, cfg: dict):
        self.default_agent = cfg["default_agent"]
        self.switch = {a: [_norm(p) for p in ps] for a, ps in cfg["switch_phrases"].items()}
        self.interrupts = [_norm(p) for p in cfg["interrupt_phrases"]]
        self.approves = [_norm(p) for p in cfg["approve_phrases"]]
        self.denies = [_norm(p) for p in cfg["deny_phrases"]]

    def route(self, transcript: str, ctx: RouteContext) -> Decision:
        text = transcript.strip()
        norm = _norm(text)
        if not norm:
            return Decision("ignore", ctx.active_agent, reason="empty transcript")

        # 1. Approval round-trip has priority when one is pending.
        if ctx.pending_approval:
            if norm in self.approves:
                return Decision("approve", ctx.pending_approval, reason="approval phrase")
            if norm in self.denies:
                return Decision("deny", ctx.pending_approval, reason="denial phrase")

        # 2. Interrupts only make sense against a running turn (guards against
        #    whisper hallucinating a lone "stop" on noise — risk R10).
        if norm in self.interrupts:
            target = ctx.active_agent if ctx.agent_running.get(ctx.active_agent) else next(
                (a for a, live in ctx.agent_running.items() if live), ""
            )
            if target:
                return Decision("interrupt", target, reason="interrupt phrase")
            return Decision("ignore", ctx.active_agent, reason="interrupt with no active turn")

        # 3. Explicit agent addressing: switch phrase alone switches; switch
        #    phrase + content dispatches the remainder to that agent.
        for agent, phrases in self.switch.items():
            for phrase in phrases:
                if norm == phrase:
                    return Decision("switch", agent, reason=f"switch phrase {phrase!r}")
                if norm.startswith(phrase + " "):
                    remainder = text[self._prefix_len(text, phrase):].lstrip(" ,.:;-")
                    if remainder:
                        return Decision("dispatch", agent, remainder,
                                        reason=f"addressed via {phrase!r}")

        # 4. Default: current active agent.
        return Decision("dispatch", ctx.active_agent, text, reason="default agent")

    @staticmethod
    def _prefix_len(original: str, norm_phrase: str) -> int:
        """Length of the raw-text prefix covering the normalized phrase words."""
        words = norm_phrase.split()
        idx, count = 0, 0
        for m in re.finditer(r"\S+", original):
            count += 1
            idx = m.end()
            if count == len(words):
                break
        return idx
