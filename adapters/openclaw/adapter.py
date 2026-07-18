"""OpenClaw adapter — WebSocket gateway RPC client (protocol v3).

Wire protocol (verified against OpenClaw 2026.4.15 dist):
  open ws://127.0.0.1:18789
  <- {type:"event", event:"connect.challenge", payload:{nonce}}
  -> {type:"req", id, method:"connect", params:{minProtocol:3, maxProtocol:3,
       client:{...}, auth:{token}, role:"operator", scopes:[...], caps:[]}}
  <- {type:"res", id, ok:true, payload:{...hello-ok...}}
  -> {type:"req", id, method:"agent",
       params:{message, sessionKey, deliver:false, idempotencyKey}}  -> {runId}
  <- {type:"event", event:"agent", payload:{runId, sessionKey, stream, data}}
       stream: assistant (data.delta/.text, data.replace) | tool (data.phase
       start/update/result, data.name, data.isError) | lifecycle (data.phase)
  -> agent.wait {runId, timeoutMs}  -> {status: ok|error|timeout|pending}
  -> chat.history {sessionKey, limit} -> {messages:[...]}  (final-reply fallback)
  -> chat.abort {sessionKey, runId?}  (interrupt)
"""

from __future__ import annotations

import asyncio
import json
import logging
import platform as _platform
import time
import uuid
from pathlib import Path
from typing import Any, AsyncIterator, Dict, Optional

import websockets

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

logger = logging.getLogger("uacr.adapter.openclaw")

OPENCLAW_CONFIG = Path.home() / ".openclaw" / "openclaw.json"
CONNECT_SCOPES = ["operator.read", "operator.write", "operator.approvals"]
CLIENT_ID = "gateway-client"  # schema-validated GATEWAY_CLIENT_IDS constant
CLIENT_MODE = "backend"
REMEDY = (
    "Check that openclaw-gateway.service is running "
    "(systemctl --user status openclaw-gateway) and that the token in "
    "uacr/config/uacr.env matches gateway.auth.token in ~/.openclaw/openclaw.json."
)


def _read_token_from_openclaw_config() -> str:
    try:
        data = json.loads(OPENCLAW_CONFIG.read_text())
        return str(data.get("gateway", {}).get("auth", {}).get("token") or "")
    except Exception:  # noqa: BLE001
        return ""


def _b64url(data: bytes) -> str:
    import base64

    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class _DeviceIdentity:
    """UACR's own Ed25519 device identity for the gateway handshake.

    Token-only connections get their operator scopes cleared by the gateway
    (clearUnboundScopes in server.impl); a signed device identity keeps them.
    Local backend clients with valid token auth skip the pairing queue
    (shouldSkipLocalBackendSelfPairing). deviceId = sha256(raw pubkey) hex,
    matching OpenClaw's fingerprintPublicKey convention.
    """

    def __init__(self, path: Path):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        if path.exists():
            stored = json.loads(path.read_text())
            self._key = serialization.load_pem_private_key(
                stored["privateKeyPem"].encode(), password=None
            )
        else:
            self._key = Ed25519PrivateKey.generate()
            pem = self._key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ).decode()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"version": 1, "privateKeyPem": pem}))
            path.chmod(0o600)
        self.raw_public = self._key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        import hashlib

        self.device_id = hashlib.sha256(self.raw_public).hexdigest()
        self.public_b64url = _b64url(self.raw_public)

    def sign_connect(self, *, role: str, scopes: list[str], signed_at_ms: int,
                     token: str, nonce: str, platform: str) -> str:
        # buildDeviceAuthPayloadV3: fields joined with "|"; deviceFamily unset -> "".
        payload = "|".join([
            "v3", self.device_id, CLIENT_ID, CLIENT_MODE, role, ",".join(scopes),
            str(signed_at_ms), token, nonce, platform.lower(), "",
        ])
        return _b64url(self._key.sign(payload.encode()))


class _GatewayClient:
    """Minimal req/res + event-stream client for one gateway connection."""

    def __init__(self, url: str, token: str, identity: "_DeviceIdentity"):
        self.url = url
        self.token = token
        self.identity = identity
        self.ws = None
        self._pending: Dict[str, asyncio.Future] = {}
        self._events: "asyncio.Queue[dict]" = asyncio.Queue(maxsize=2000)
        self._reader: Optional[asyncio.Task] = None
        self.connected = asyncio.Event()

    async def connect(self) -> dict:
        self.ws = await websockets.connect(
            self.url, max_size=20 * 1024 * 1024, ping_interval=20, ping_timeout=20
        )
        self._reader = asyncio.create_task(self._read_loop(), name="openclaw-reader")
        # The gateway sends connect.challenge first; its nonce goes into the
        # signed device-auth payload (required to keep operator scopes).
        try:
            nonce = await asyncio.wait_for(self._wait_challenge(), timeout=10)
        except asyncio.TimeoutError as exc:
            raise ConnectionError("gateway sent no connect.challenge") from exc

        platform = _platform.system().lower()
        signed_at = int(time.time() * 1000)
        signature = self.identity.sign_connect(
            role="operator", scopes=CONNECT_SCOPES, signed_at_ms=signed_at,
            token=self.token, nonce=nonce, platform=platform,
        )
        hello = await self.request("connect", {
            "minProtocol": 3,
            "maxProtocol": 3,
            "client": {
                "id": CLIENT_ID,
                "displayName": "UACR Voice Runtime",
                "version": "0.1.0",
                "platform": platform,
                "mode": CLIENT_MODE,
                "instanceId": uuid.uuid4().hex[:12],
            },
            "caps": [],
            "auth": {"token": self.token},
            "role": "operator",
            "scopes": CONNECT_SCOPES,
            "device": {
                "id": self.identity.device_id,
                "publicKey": self.identity.public_b64url,
                "signature": signature,
                "signedAt": signed_at,
                "nonce": nonce,
            },
        }, timeout=10)
        self.connected.set()
        return hello or {}

    async def _wait_challenge(self) -> str:
        while True:
            evt = await self._events.get()
            if evt.get("event") == "connect.challenge":
                nonce = str((evt.get("payload") or {}).get("nonce") or "").strip()
                if nonce:
                    return nonce

    async def _read_loop(self) -> None:
        try:
            async for raw in self.ws:
                try:
                    frame = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                ftype = frame.get("type")
                if ftype == "event":
                    try:
                        self._events.put_nowait(frame)
                    except asyncio.QueueFull:
                        pass
                elif ftype == "res":
                    fut = self._pending.get(frame.get("id"))
                    if fut and not fut.done():
                        if frame.get("ok"):
                            fut.set_result(frame.get("payload"))
                        else:
                            err = frame.get("error") or {}
                            fut.set_exception(RuntimeError(
                                f"{err.get('code', 'error')}: {err.get('message', 'unknown')}"
                            ))
        except Exception as exc:  # noqa: BLE001
            logger.debug("gateway socket closed: %s", exc)
        finally:
            self.connected.clear()
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("gateway connection lost"))
            self._pending.clear()
            try:
                self._events.put_nowait({"event": "_closed"})
            except asyncio.QueueFull:
                pass

    async def request(self, method: str, params: dict,
                      timeout: Optional[float] = 30) -> Any:
        if self.ws is None:
            raise ConnectionError("not connected")
        rid = uuid.uuid4().hex
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        await self.ws.send(json.dumps(
            {"type": "req", "id": rid, "method": method, "params": params}
        ))
        try:
            return await (asyncio.wait_for(fut, timeout) if timeout else fut)
        finally:
            self._pending.pop(rid, None)

    async def events(self) -> AsyncIterator[dict]:
        while True:
            evt = await self._events.get()
            if evt.get("event") == "_closed":
                return
            yield evt

    async def close(self) -> None:
        if self._reader:
            self._reader.cancel()
        if self.ws:
            try:
                await self.ws.close()
            except Exception:  # noqa: BLE001
                pass
        self.ws = None


def _extract_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(
            p.get("text", "") for p in content
            if isinstance(p, dict) and p.get("type") == "text"
        ).strip()
    return ""


class Adapter(AgentAdapter):
    def __init__(self) -> None:
        self._client: Optional[_GatewayClient] = None
        self._url = ""
        self._token = ""
        self._id = "openclaw"
        self._identity: Optional[_DeviceIdentity] = None
        self._lock = asyncio.Lock()

    async def _ensure_client(self) -> _GatewayClient:
        async with self._lock:
            if self._client and self._client.connected.is_set():
                return self._client
            if self._client:
                await self._client.close()
            self._client = _GatewayClient(self._url, self._token, self._identity)
            await self._client.connect()
            return self._client

    async def initialize(self, config: AdapterConfig, publish: EventPublisher) -> None:
        self._id = config.id
        self._url = config.settings.get("url", config.manifest["connection"]["url"])
        token_env = config.settings.get(
            "token_env", config.manifest["connection"]["auth_env"]
        )
        self._token = config.secret(token_env) or _read_token_from_openclaw_config()
        if not self._token:
            raise AdapterInitError("no OpenClaw gateway token found", remedy=REMEDY)
        self._identity = _DeviceIdentity(Path(config.data_dir) / "device.json")
        try:
            client = await self._ensure_client()
            await client.request("health", {}, timeout=10)
        except AdapterInitError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise AdapterInitError(
                f"OpenClaw gateway unreachable at {self._url} ({exc})", remedy=REMEDY
            ) from exc

    async def shutdown(self) -> None:
        if self._client:
            await self._client.close()

    async def start_session(self, hint: Optional[str] = None) -> SessionRef:
        return SessionRef(agent_id=self._id, key=hint or "uacr:default")

    async def send_message(
        self, session: SessionRef, text: str, meta: TurnMeta
    ) -> TurnHandle:
        client = await self._ensure_client()
        params = {
            "message": text,
            "sessionKey": session.key,
            "deliver": False,
            "idempotencyKey": uuid.uuid4().hex,
        }
        # Per-turn voice persona: the gateway's `agent` method accepts
        # extraSystemPrompt (verified in server.impl). This shapes ONLY this
        # turn; Jarvis's persistent SOUL/IDENTITY files are never touched.
        if meta.system_hint:
            params["extraSystemPrompt"] = meta.system_hint
        payload = await client.request("agent", params, timeout=30)
        run_id = (payload or {}).get("runId") or ""
        if not run_id:
            raise RuntimeError(f"gateway 'agent' returned no runId: {payload}")
        return TurnHandle(
            agent_id=self._id, turn_id=meta.turn_id, native_id=run_id,
            session=session, extra={"uacr_session": meta.uacr_session},
        )

    async def stream_response(self, handle: TurnHandle) -> AsyncIterator[Dict[str, Any]]:
        client = await self._ensure_client()
        run_id, sess, turn = handle.native_id, handle.extra.get("uacr_session"), handle.turn_id

        def evt(etype: str, data: dict, raw: dict | None = None):
            return make_event(self._id, etype, data, session=sess, turn=turn, raw=raw)

        yield evt("agent.run.started", {"run_id": run_id})

        # Completion safety net: agent.wait resolves even if we miss events.
        wait_task = asyncio.create_task(
            client.request("agent.wait", {"runId": run_id, "timeoutMs": 600_000},
                           timeout=None)
        )
        text_buf = ""
        seen_tools: set[str] = set()
        try:
            events_iter = client.events().__aiter__()
            while True:
                get_evt = asyncio.create_task(events_iter.__anext__())
                done, _ = await asyncio.wait(
                    {get_evt, wait_task}, return_when=asyncio.FIRST_COMPLETED
                )
                if get_evt in done:
                    try:
                        frame = get_evt.result()
                    except StopAsyncIteration:
                        break  # socket closed; fall through to wait_task result
                    if frame.get("event") != "agent":
                        continue
                    p = frame.get("payload") or {}
                    if p.get("runId") != run_id:
                        continue
                    stream, data = p.get("stream"), p.get("data") or {}
                    if stream == "assistant":
                        text = data.get("text")
                        delta = data.get("delta") or ""
                        if data.get("replace") is True and isinstance(text, str):
                            text_buf = text
                        elif delta:
                            text_buf += delta
                        elif isinstance(text, str) and not text_buf:
                            text_buf = text
                        if delta or text:
                            yield evt("agent.message.delta", {"text": delta or text or ""})
                    elif stream == "tool":
                        phase = data.get("phase")
                        name = data.get("name") or "a tool"
                        tcid = data.get("toolCallId") or name
                        if phase == "start" and tcid not in seen_tools:
                            seen_tools.add(tcid)
                            yield evt("agent.tool.started",
                                      {"tool": name,
                                       "preview": str(data.get("args", ""))[:200]})
                        elif phase == "result":
                            yield evt("agent.tool.completed",
                                      {"tool": name, "ok": not data.get("isError")})
                    elif stream == "lifecycle":
                        phase = str(data.get("phase", ""))
                        if phase in ("end", "done", "complete", "completed"):
                            break
                        if phase in ("error", "failed"):
                            yield evt("agent.run.failed",
                                      {"error": _extract_text(data.get("error"))
                                       or "agent reported an error"}, raw=data)
                            return
                else:
                    get_evt.cancel()
                    break  # agent.wait resolved first
        finally:
            if not wait_task.done():
                # Keep the safety net running only long enough to conclude.
                try:
                    await asyncio.wait_for(asyncio.shield(wait_task), timeout=15)
                except Exception:  # noqa: BLE001
                    wait_task.cancel()

        status = "ok"
        try:
            result = wait_task.result() if wait_task.done() else {}
            status = (result or {}).get("status", "ok")
        except Exception as exc:  # noqa: BLE001
            logger.debug("agent.wait failed: %s", exc)

        final = text_buf.strip()
        if not final:
            final = await self._latest_reply(client, handle.session.key)
        if status in ("ok", "timeout") and final:
            yield evt("agent.message.final", {"text": final})
            yield evt("agent.run.completed", {"text": final})
        elif status == "ok":
            yield evt("agent.run.completed", {"text": ""})
        else:
            yield evt("agent.run.failed", {"error": f"agent.wait status: {status}"})

    async def _latest_reply(self, client: _GatewayClient, session_key: str) -> str:
        try:
            history = await client.request(
                "chat.history", {"sessionKey": session_key, "limit": 20}, timeout=15
            )
            messages = (history or {}).get("messages") or []
            for msg in reversed(messages):
                if isinstance(msg, dict) and msg.get("role") == "assistant":
                    text = _extract_text(msg.get("content"))
                    if text:
                        return text
        except Exception as exc:  # noqa: BLE001
            logger.debug("chat.history fallback failed: %s", exc)
        return ""

    async def interrupt(self, handle: TurnHandle, reason: str = "") -> bool:
        try:
            client = await self._ensure_client()
            await client.request("chat.abort", {
                "sessionKey": handle.session.key, "runId": handle.native_id,
            }, timeout=10)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("chat.abort failed: %s", exc)
            return False

    async def get_status(self) -> AdapterStatus:
        t0 = time.monotonic()
        try:
            client = await self._ensure_client()
            await client.request("health", {}, timeout=5)
            return AdapterStatus("ok", latency_ms=(time.monotonic() - t0) * 1000)
        except Exception as exc:  # noqa: BLE001
            return AdapterStatus("unavailable", str(exc))
