"""Event bus: in-process pub/sub, ring buffer, JSONL sink, and the
loopback HTTP/WS observability server on 127.0.0.1:7477.

Endpoints:
  GET  /health    — daemon + adapter status
  GET  /ws        — WebSocket: replays the ring buffer, then streams live
  POST /say       — {"text": ...} speak text via TTS (loopback only)
  POST /simulate  — {"text": ...} inject a turn as if spoken (loopback only)
"""

from __future__ import annotations

import asyncio
import collections
import json
import logging
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Optional, Set

from aiohttp import WSMsgType, web

logger = logging.getLogger("uacr.bus")

_REDACT_KEYS = ("key", "token", "secret", "password", "authorization")


def _redact(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: ("<redacted>" if any(s in k.lower() for s in _REDACT_KEYS) else _redact(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_redact(x) for x in obj]
    return obj


class EventBus:
    def __init__(self, home: Path, ring_size: int = 500):
        self._subs: Set[asyncio.Queue] = set()
        self._ring: collections.deque = collections.deque(maxlen=ring_size)
        self._log_dir = home / "logs"
        self._log_dir.mkdir(parents=True, exist_ok=True)
        self._log_fh = None
        self._log_day = ""

    def _sink(self, evt: Dict[str, Any]) -> None:
        day = evt["ts"][:10]
        if day != self._log_day:
            if self._log_fh:
                self._log_fh.close()
            self._log_day = day
            path = self._log_dir / f"events-{day.replace('-', '')}.jsonl"
            self._log_fh = open(path, "a", buffering=1)
        self._log_fh.write(json.dumps(_redact(evt), ensure_ascii=False) + "\n")

    async def publish(self, evt: Dict[str, Any]) -> None:
        self._ring.append(evt)
        try:
            self._sink(evt)
        except Exception:
            logger.exception("event sink write failed")
        for q in list(self._subs):
            try:
                q.put_nowait(evt)
            except asyncio.QueueFull:
                pass  # slow observer: drop for them, never block the runtime

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subs.discard(q)

    @property
    def ring(self):
        return list(self._ring)


class BusServer:
    """aiohttp app exposing the bus. Loopback-only by construction + checks."""

    def __init__(
        self,
        bus: EventBus,
        host: str,
        port: int,
        health_fn: Callable[[], Awaitable[Dict[str, Any]]],
        say_fn: Callable[[str], Awaitable[None]],
        simulate_fn: Callable[[str], Awaitable[Dict[str, Any]]],
    ):
        self.bus = bus
        self.host, self.port = host, port
        self._health_fn = health_fn
        self._say_fn = say_fn
        self._simulate_fn = simulate_fn
        self._runner: Optional[web.AppRunner] = None
        self._started = time.monotonic()

    def _local_only(self, request: web.Request) -> Optional[web.Response]:
        if request.remote not in ("127.0.0.1", "::1", None):
            return web.json_response({"error": "loopback only"}, status=403)
        return None

    async def _health(self, request: web.Request) -> web.Response:
        deny = self._local_only(request)
        if deny:
            return deny
        payload = await self._health_fn()
        payload["uptime_s"] = round(time.monotonic() - self._started, 1)
        return web.json_response(payload)

    async def _ws(self, request: web.Request) -> web.WebSocketResponse:
        deny = self._local_only(request)
        if deny:
            raise web.HTTPForbidden(text="loopback only")
        ws = web.WebSocketResponse(heartbeat=30)
        await ws.prepare(request)
        for evt in self.bus.ring:
            await ws.send_json(evt)
        q = self.bus.subscribe()
        try:
            sender = asyncio.create_task(self._pump(ws, q))
            async for msg in ws:  # drain client frames; close on error
                if msg.type in (WSMsgType.ERROR, WSMsgType.CLOSE):
                    break
        finally:
            self.bus.unsubscribe(q)
            sender.cancel()
        return ws

    @staticmethod
    async def _pump(ws: web.WebSocketResponse, q: asyncio.Queue) -> None:
        while True:
            evt = await q.get()
            await ws.send_json(evt)

    async def _say(self, request: web.Request) -> web.Response:
        deny = self._local_only(request)
        if deny:
            return deny
        body = await request.json()
        text = str(body.get("text", "")).strip()
        if not text:
            return web.json_response({"error": "missing text"}, status=400)
        await self._say_fn(text)
        return web.json_response({"ok": True})

    async def _simulate(self, request: web.Request) -> web.Response:
        deny = self._local_only(request)
        if deny:
            return deny
        body = await request.json()
        text = str(body.get("text", "")).strip()
        if not text:
            return web.json_response({"error": "missing text"}, status=400)
        result = await self._simulate_fn(text)
        return web.json_response(result)

    async def start(self) -> None:
        app = web.Application()
        app.router.add_get("/health", self._health)
        app.router.add_get("/ws", self._ws)
        app.router.add_post("/say", self._say)
        app.router.add_post("/simulate", self._simulate)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, self.host, self.port)
        await site.start()
        logger.info("bus server listening on http://%s:%s", self.host, self.port)

    async def stop(self) -> None:
        if self._runner:
            await self._runner.cleanup()
