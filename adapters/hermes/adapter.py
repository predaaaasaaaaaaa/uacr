"""Hermes adapter — speaks the api_server platform's runs API.

Wire protocol (verified against hermes-agent 0.17.0 source,
gateway/platforms/api_server.py):

  POST /v1/runs {"input": text, "session_id": sid}    -> 202 {"run_id"}
  GET  /v1/runs/{id}/events                            -> SSE "data: {...}"
       events: run.started? message.delta tool.started tool.completed
               reasoning.available approval.request approval.responded
               run.completed(output) run.failed(error) run.cancelled
  POST /v1/runs/{id}/stop                              -> {"status":"stopping"}
  POST /v1/runs/{id}/approval {"choice": "once"|"deny"}
  Auth: Authorization: Bearer $API_SERVER_KEY (all endpoints)
"""

from __future__ import annotations

import json
import logging
from typing import Any, AsyncIterator, Dict, Optional

import aiohttp

from uacr.adapter_api import (
    AdapterConfig,
    AdapterInitError,
    AdapterStatus,
    AgentAdapter,
    EventPublisher,
    SessionRef,
    TurnHandle,
    TurnMeta,
    make_event,
)

logger = logging.getLogger("uacr.adapter.hermes")

REMEDY = (
    "Enable Hermes' API once: add API_SERVER_ENABLED=true and API_SERVER_KEY "
    "to ~/.hermes/.env, restart hermes-gateway.service, and put the key in "
    "uacr/config/uacr.env as HERMES_API_SERVER_KEY."
)


class Adapter(AgentAdapter):
    def __init__(self) -> None:
        self._http: Optional[aiohttp.ClientSession] = None
        self._base = ""
        self._key = ""
        self._id = "hermes"

    def _headers(self) -> Dict[str, str]:
        return {"Authorization": f"Bearer {self._key}"} if self._key else {}

    async def initialize(self, config: AdapterConfig, publish: EventPublisher) -> None:
        self._id = config.id
        self._base = config.settings.get(
            "base_url", config.manifest["connection"]["base_url"]
        ).rstrip("/")
        key_env = config.settings.get(
            "api_key_env", config.manifest["connection"]["auth_env"]
        )
        self._key = config.secret(key_env) or ""
        if self._http is None or self._http.closed:
            self._http = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=30, connect=5)
            )
        try:
            async with self._http.get(
                f"{self._base}/health", headers=self._headers()
            ) as resp:
                if resp.status == 401:
                    raise AdapterInitError(
                        "Hermes rejected the API key", remedy=REMEDY
                    )
                if resp.status != 200:
                    raise AdapterInitError(
                        f"Hermes /health returned {resp.status}", remedy=REMEDY
                    )
        except AdapterInitError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise AdapterInitError(
                f"Hermes api_server unreachable at {self._base} ({exc})", remedy=REMEDY
            ) from exc

    async def shutdown(self) -> None:
        if self._http and not self._http.closed:
            await self._http.close()

    async def start_session(self, hint: Optional[str] = None) -> SessionRef:
        # Hermes creates/attaches sessions implicitly via session_id on /v1/runs.
        return SessionRef(agent_id=self._id, key=hint or "uacr:default")

    async def send_message(
        self, session: SessionRef, text: str, meta: TurnMeta
    ) -> TurnHandle:
        payload = {"input": text, "session_id": session.key}
        # Per-turn voice persona: Hermes' /v1/runs accepts `instructions`
        # (ephemeral system prompt for this run only). Persistent Hermes
        # config/SOUL is untouched.
        if meta.system_hint:
            payload["instructions"] = meta.system_hint
        async with self._http.post(
            f"{self._base}/v1/runs", json=payload, headers=self._headers()
        ) as resp:
            body = await resp.json()
            if resp.status != 202:
                raise RuntimeError(f"POST /v1/runs -> {resp.status}: {body}")
        return TurnHandle(
            agent_id=self._id,
            turn_id=meta.turn_id,
            native_id=body["run_id"],
            session=session,
            extra={"uacr_session": meta.uacr_session},
        )

    async def stream_response(self, handle: TurnHandle) -> AsyncIterator[Dict[str, Any]]:
        run_id = handle.native_id
        sess, turn = handle.extra.get("uacr_session"), handle.turn_id
        url = f"{self._base}/v1/runs/{run_id}/events"

        def evt(etype: str, data: dict, raw: dict | None = None):
            return make_event(self._id, etype, data, session=sess, turn=turn, raw=raw)

        yield evt("agent.run.started", {"run_id": run_id})
        timeout = aiohttp.ClientTimeout(total=None, sock_read=90)
        message_buf: list[str] = []
        async with self._http.get(url, headers=self._headers(), timeout=timeout) as resp:
            if resp.status != 200:
                yield evt("agent.run.failed",
                          {"error": f"SSE endpoint returned {resp.status}"})
                return
            async for raw_line in resp.content:
                line = raw_line.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                try:
                    event = json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    continue
                kind = event.get("event", "")
                if kind == "message.delta":
                    delta = event.get("delta", "")
                    message_buf.append(delta)
                    yield evt("agent.message.delta", {"text": delta})
                elif kind == "tool.started":
                    yield evt("agent.tool.started",
                              {"tool": event.get("tool"),
                               "preview": event.get("preview")}, raw=event)
                elif kind == "tool.completed":
                    yield evt("agent.tool.completed",
                              {"tool": event.get("tool"),
                               "ok": not event.get("error", False)}, raw=event)
                elif kind == "reasoning.available":
                    yield evt("agent.progress", {"note": "reasoning available"})
                elif kind == "approval.request":
                    # Approvals resolve per-run: approval_id == run_id.
                    yield evt("agent.approval.request",
                              {"approval_id": run_id,
                               "summary": event.get("command")
                               or event.get("summary")
                               or event.get("tool")
                               or "a sensitive action",
                               "choices": event.get("choices")}, raw=event)
                elif kind == "approval.responded":
                    yield evt("agent.approval.responded",
                              {"choice": event.get("choice")})
                elif kind == "run.completed":
                    text = event.get("output") or "".join(message_buf)
                    yield evt("agent.message.final", {"text": text})
                    yield evt("agent.run.completed",
                              {"text": text, "usage": event.get("usage")})
                    return
                elif kind == "run.failed":
                    yield evt("agent.run.failed",
                              {"error": event.get("error", "unknown error")})
                    return
                elif kind == "run.cancelled":
                    yield evt("agent.run.cancelled", {"reason": "stopped"})
                    return
        # SSE closed without a terminal event: fall back to polling run status.
        status = await self._run_status(run_id)
        final = (status or {}).get("output") or "".join(message_buf)
        state = (status or {}).get("status", "")
        if state == "completed":
            yield evt("agent.message.final", {"text": final})
            yield evt("agent.run.completed", {"text": final})
        elif state == "cancelled":
            yield evt("agent.run.cancelled", {"reason": "stopped"})
        else:
            yield evt("agent.run.failed",
                      {"error": (status or {}).get("error", "stream ended unexpectedly")})

    async def _run_status(self, run_id: str) -> Optional[dict]:
        try:
            async with self._http.get(
                f"{self._base}/v1/runs/{run_id}", headers=self._headers()
            ) as resp:
                if resp.status == 200:
                    return await resp.json()
        except Exception:  # noqa: BLE001
            pass
        return None

    async def interrupt(self, handle: TurnHandle, reason: str = "") -> bool:
        try:
            async with self._http.post(
                f"{self._base}/v1/runs/{handle.native_id}/stop",
                headers=self._headers(),
            ) as resp:
                return resp.status == 200
        except Exception:  # noqa: BLE001
            return False

    async def resolve_approval(
        self, approval_id: str, decision: bool, note: str = ""
    ) -> None:
        choice = "once" if decision else "deny"
        async with self._http.post(
            f"{self._base}/v1/runs/{approval_id}/approval",
            json={"choice": choice},
            headers=self._headers(),
        ) as resp:
            if resp.status != 200:
                body = await resp.text()
                raise RuntimeError(f"approval failed ({resp.status}): {body[:200]}")

    async def get_status(self) -> AdapterStatus:
        try:
            async with self._http.get(
                f"{self._base}/health", headers=self._headers(),
                timeout=aiohttp.ClientTimeout(total=5),
            ) as resp:
                if resp.status == 200:
                    return AdapterStatus("ok")
                return AdapterStatus("degraded", f"health -> {resp.status}")
        except Exception as exc:  # noqa: BLE001
            return AdapterStatus("unavailable", str(exc))
