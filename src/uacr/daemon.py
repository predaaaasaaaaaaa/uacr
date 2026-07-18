"""uacrd — the UACR daemon. Wires hotkey → capture → STT → router →
adapters → event bus → narration → TTS. See docs/04-runtime-spec.md.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import time
from pathlib import Path
from typing import Dict, Optional, Tuple

from uacr import __version__
from uacr.adapter_api import TurnHandle, TurnMeta
from uacr.adapters_host import AdapterHost
from uacr.audio import Recorder, play_earcon, rms
from uacr.bus import BusServer, EventBus
from uacr.config import load_config
from uacr.events import TERMINAL_EVENTS, make_event
from uacr.hotkey import HotkeyListener, HotkeyUnavailable
from uacr.narration import NarrationGovernor
from uacr.router import Decision, RouteContext, Router
from uacr.sessions import SessionStore
from uacr.stt import STTEngine
from uacr.tts import Speaker

logger = logging.getLogger("uacr.daemon")

TAP_MAX_MS = 250          # press shorter than this = tap, not speech
DOUBLE_TAP_WINDOW_S = 0.6


class Daemon:
    def __init__(self, cfg: dict, enable_hotkey: bool = True):
        self.cfg = cfg
        self.home = Path(cfg["_home"])
        self.enable_hotkey = enable_hotkey
        self.loop: Optional[asyncio.AbstractEventLoop] = None

        self.bus = EventBus(self.home, cfg["bus"]["ring_buffer"])
        self.store = SessionStore(self.home / "state" / "uacr.db")
        self.speaker = Speaker(cfg["tts"], on_state=self._speech_state)
        self.governor = NarrationGovernor(cfg["narration"], self.speaker)
        self.stt = STTEngine(
            model=cfg["stt"]["model"], device=cfg["stt"]["device"],
            compute_type=cfg["stt"]["compute_type"], language=cfg["stt"]["language"],
        )
        self.recorder = Recorder(
            sample_rate=cfg["audio"]["sample_rate"], channels=cfg["audio"]["channels"],
            device=cfg["audio"]["input_device"],
            max_seconds=cfg["audio"]["max_recording_seconds"],
        )
        self.router = Router(cfg["router"])
        self.host = AdapterHost(self.home, cfg, self.bus.publish)
        self.server = BusServer(
            self.bus, cfg["bus"]["host"], cfg["bus"]["port"],
            health_fn=self._health, say_fn=self._say, simulate_fn=self._simulate,
        )

        self.active_agent: str = cfg["router"]["default_agent"]
        # agent_id -> (handle, consumer task)
        self.active_turns: Dict[str, Tuple[TurnHandle, asyncio.Task]] = {}
        # agent_id -> approval_id
        self.pending_approvals: Dict[str, str] = {}
        self.hotkey: Optional[HotkeyListener] = None
        self.hotkey_state = "disabled"
        self._last_taps: list[float] = []
        self._stopping = False

    # ── bus server callbacks ─────────────────────────────────────────────
    async def _health(self) -> dict:
        return {
            "ok": True,
            "version": __version__,
            "voice": {
                "hotkey": self.hotkey_state,
                "recording": self.recorder.recording,
                "speaking": self.speaker.speaking,
                "stt_model": self.stt.model_name,
            },
            "active_agent": self.active_agent,
            "active_turns": {a: h.turn_id for a, (h, _) in self.active_turns.items()},
            "adapters": self.host.health(),
        }

    async def _say(self, text: str) -> None:
        await self.speaker.say(text)

    async def _simulate(self, text: str) -> dict:
        decision = await self.dispatch(text, source="simulate")
        return {"ok": True, "action": decision.action, "agent": decision.agent,
                "reason": decision.reason}

    async def _speech_state(self, state: str, info: dict) -> None:
        await self.bus.publish(make_event("voice", f"voice.speech.{state}", info))

    # ── push-to-talk ─────────────────────────────────────────────────────
    def _on_press(self) -> None:
        asyncio.ensure_future(self._press())

    def _on_release(self) -> None:
        asyncio.ensure_future(self._release())

    async def _press(self) -> None:
        await self.speaker.stop()  # barge-in: silence TTS the moment the key goes down
        if self.recorder.recording:
            return
        try:
            self.recorder.start()
        except Exception as exc:  # noqa: BLE001
            logger.error("mic capture failed: %s", exc)
            await self.bus.publish(make_event("voice", "voice.error", {"error": str(exc)}))
            await play_earcon("error")
            return
        await self.bus.publish(make_event("voice", "voice.ptt.start"))
        if self.cfg["audio"]["earcons"]:
            await play_earcon("start")

    async def _release(self) -> None:
        if not self.recorder.recording:
            return
        duration = self.recorder.duration_ms
        audio = self.recorder.stop()
        await self.bus.publish(make_event("voice", "voice.ptt.stop", {"duration_ms": duration}))

        if duration < TAP_MAX_MS:
            await self._handle_tap()
            return
        if self.cfg["audio"]["earcons"]:
            await play_earcon("stop")

        level = rms(audio)
        if level < self.cfg["audio"]["min_rms"]:
            logger.debug("capture below RMS gate (%.4f) — discarded", level)
            return

        t0 = time.monotonic()
        text, confidence = await self.stt.transcribe(audio)
        stt_ms = round((time.monotonic() - t0) * 1000)
        if not text:
            await self.bus.publish(make_event(
                "voice", "voice.transcript.final",
                {"text": "", "confidence": 0.0, "stt_ms": stt_ms, "discarded": True},
            ))
            return
        await self.bus.publish(make_event(
            "voice", "voice.transcript.final",
            {"text": text, "confidence": round(confidence, 3), "stt_ms": stt_ms},
        ))
        await self.dispatch(text, source="voice")

    async def _handle_tap(self) -> None:
        """Taps: double-tap = cancel speech + interrupt the active turn."""
        now = time.monotonic()
        self._last_taps = [t for t in self._last_taps if now - t < DOUBLE_TAP_WINDOW_S]
        self._last_taps.append(now)
        if len(self._last_taps) >= 2 and self.cfg["hotkey"]["double_tap_cancel"]:
            self._last_taps.clear()
            await self.speaker.stop()
            for agent_id in list(self.active_turns):
                await self._interrupt(agent_id, "double-tap cancel")

    # ── routing & dispatch ───────────────────────────────────────────────
    async def dispatch(self, text: str, source: str) -> Decision:
        ctx = RouteContext(
            active_agent=self.active_agent,
            agent_running={a: True for a in self.active_turns},
            pending_approval=next(iter(self.pending_approvals), None),
        )
        decision = self.router.route(text, ctx)
        await self.bus.publish(make_event(
            "router", "router.dispatch",
            {"action": decision.action, "agent": decision.agent,
             "reason": decision.reason, "input_source": source},
        ))

        if decision.action == "ignore":
            return decision
        if decision.action == "switch":
            self.active_agent = decision.agent
            await self.speaker.say(f"Okay, talking to {decision.agent} now.")
            return decision
        if decision.action == "interrupt":
            await self._interrupt(decision.agent, "voice interrupt")
            return decision
        if decision.action in ("approve", "deny"):
            await self._resolve_approval(decision.agent, decision.action == "approve")
            return decision

        # dispatch
        loaded = self.host.get(decision.agent)
        if loaded is None or loaded.state == "unavailable":
            remedy = (loaded.remedy if loaded else "") or "adapter not loaded"
            await self.speaker.say(f"{decision.agent} is unreachable. {remedy}")
            return decision
        self.active_agent = decision.agent
        await self._start_turn(decision.agent, decision.text, source=source)
        return decision

    def _voice_persona_hint(self) -> Optional[str]:
        """The per-turn voice-mode overlay, or None if disabled/empty."""
        persona = self.cfg.get("persona", {})
        if not persona.get("enabled"):
            return None
        prompt = (persona.get("voice_mode_prompt") or "").strip()
        return prompt or None

    async def _start_turn(self, agent_id: str, text: str, source: str = "voice") -> None:
        loaded = self.host.get(agent_id)
        adapter = loaded.adapter

        def _factory(uacr_session: str) -> str:
            return f"uacr:{uacr_session}"

        uacr_session, agent_session = self.store.get_or_create(agent_id, _factory)
        turn_id = self.store.new_turn(agent_id, uacr_session, text)
        # Voice and simulate turns are spoken aloud → attach the JARVIS voice
        # persona. An 'api' turn (raw programmatic) gets the agent's own voice.
        hint = self._voice_persona_hint() if source in ("voice", "simulate") else None
        meta = TurnMeta(uacr_session=uacr_session, turn_id=turn_id,
                        source=source, system_hint=hint)

        from uacr.adapter_api import SessionRef

        session = SessionRef(agent_id=agent_id, key=agent_session)
        try:
            handle = await asyncio.wait_for(
                adapter.send_message(session, text, meta), timeout=15
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("send_message to %s failed", agent_id)
            self.store.finish_turn(turn_id, "failed", None)
            await self.bus.publish(make_event(
                agent_id, "agent.run.failed", {"error": str(exc)},
                session=uacr_session, turn=turn_id,
            ))
            return
        task = asyncio.create_task(
            self._consume(agent_id, handle), name=f"turn-{turn_id}"
        )
        self.active_turns[agent_id] = (handle, task)

    async def _consume(self, agent_id: str, handle: TurnHandle) -> None:
        loaded = self.host.get(agent_id)
        final_text, status = None, "failed"
        try:
            async for evt in loaded.adapter.stream_response(handle):
                await self.bus.publish(evt)
                etype = evt.get("type", "")
                if etype == "agent.approval.request":
                    self.pending_approvals[agent_id] = evt["data"].get("approval_id", "")
                elif etype in ("agent.approval.responded",):
                    self.pending_approvals.pop(agent_id, None)
                if etype in TERMINAL_EVENTS:
                    status = etype.rsplit(".", 1)[-1]
                    final_text = evt["data"].get("text")
                    break
        except Exception as exc:  # noqa: BLE001
            logger.exception("stream from %s broke", agent_id)
            await self.bus.publish(make_event(
                agent_id, "agent.run.failed", {"error": f"stream error: {exc}"},
                turn=handle.turn_id,
            ))
        finally:
            self.store.finish_turn(handle.turn_id, status, final_text)
            self.active_turns.pop(agent_id, None)
            self.pending_approvals.pop(agent_id, None)

    async def _interrupt(self, agent_id: str, reason: str) -> None:
        entry = self.active_turns.get(agent_id)
        if not entry:
            return
        handle, _task = entry
        loaded = self.host.get(agent_id)
        try:
            ok = await loaded.adapter.interrupt(handle, reason)
        except Exception as exc:  # noqa: BLE001
            logger.warning("interrupt on %s failed: %s", agent_id, exc)
            ok = False
        if not ok:
            await self.speaker.say(f"{agent_id} can't be interrupted; muting updates.")

    async def _resolve_approval(self, agent_id: str, approve: bool) -> None:
        approval_id = self.pending_approvals.get(agent_id)
        loaded = self.host.get(agent_id)
        if not approval_id or not loaded:
            await self.speaker.say("There is nothing waiting for approval.")
            return
        try:
            await loaded.adapter.resolve_approval(approval_id, approve)
            self.pending_approvals.pop(agent_id, None)
            await self.speaker.say("Approved." if approve else "Denied.")
        except Exception as exc:  # noqa: BLE001
            await self.speaker.say(f"Could not resolve the approval: {exc}")

    # ── narration pump ───────────────────────────────────────────────────
    async def _narration_pump(self) -> None:
        q = self.bus.subscribe()
        try:
            while True:
                evt = await q.get()
                if evt.get("type", "").startswith(("agent.", "adapter.")):
                    try:
                        await self.governor.handle(evt)
                    except Exception:  # noqa: BLE001
                        logger.exception("narration failed for %s", evt.get("type"))
        finally:
            self.bus.unsubscribe(q)

    # ── lifecycle ────────────────────────────────────────────────────────
    async def run(self) -> None:
        self.loop = asyncio.get_running_loop()
        await self.server.start()
        self.speaker.start()
        asyncio.create_task(self._narration_pump(), name="narration")
        asyncio.create_task(self.stt.warmup(), name="stt-warmup")
        await self.host.load_all()

        if self.enable_hotkey:
            self.hotkey = HotkeyListener(
                self.cfg["hotkey"]["key"], self.loop, self._on_press, self._on_release
            )
            try:
                self.hotkey.start()
                self.hotkey_state = f"active ({self.cfg['hotkey']['key']})"
            except HotkeyUnavailable as exc:
                self.hotkey_state = f"unavailable: {exc}"
                logger.error("hotkey disabled: %s", exc)
                await self.bus.publish(make_event("core", "voice.error", {"error": str(exc)}))
        else:
            self.hotkey_state = "disabled (--no-hotkey)"

        await self.bus.publish(make_event(
            "core", "core.started",
            {"version": __version__, "hotkey": self.hotkey_state,
             "agents": list(self.host.adapters)},
        ))
        logger.info("UACR %s up — hotkey=%s bus=http://%s:%s",
                    __version__, self.hotkey_state,
                    self.cfg["bus"]["host"], self.cfg["bus"]["port"])

        stop = asyncio.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            self.loop.add_signal_handler(sig, stop.set)
        await stop.wait()
        await self.shutdown()

    async def shutdown(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        logger.info("shutting down…")
        if self.hotkey:
            self.hotkey.stop()
        for agent_id, (_h, task) in list(self.active_turns.items()):
            task.cancel()
        await self.host.shutdown()
        await self.speaker.close()
        await self.server.stop()
        self.store.close()


def main() -> None:
    parser = argparse.ArgumentParser(prog="uacrd", description="UACR daemon")
    parser.add_argument("--config", default=None, help="path to uacr.yaml")
    parser.add_argument("--no-hotkey", action="store_true",
                        help="run without the X11 hotkey listener (use /simulate)")
    parser.add_argument("--log-level", default=None)
    args = parser.parse_args()

    cfg = load_config(args.config)
    level = args.log_level or cfg["logging"]["level"]
    logging.basicConfig(
        level=getattr(logging, str(level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    daemon = Daemon(cfg, enable_hotkey=not args.no_hotkey)
    try:
        asyncio.run(daemon.run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
