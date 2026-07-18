# Agent Adapter Specification (v1)

The adapter is the **only** thing UACR knows about an agent. The runtime communicates
exclusively with adapters; adapters communicate with agents over the agents' native,
public APIs. This spec is normative for every adapter, including the two reference
adapters (Hermes, OpenClaw).

## 1. Packaging

An adapter is a directory dropped under `adapters/`:

```
adapters/<agent_id>/
├── manifest.yaml     # declarative: identity, capabilities, transport, config keys
└── adapter.py        # implements AgentAdapter (async)
```

Adapters are loaded at daemon start (and on `SIGHUP` reload). A broken adapter must
never take the runtime down: load errors mark the agent `unavailable` on the bus.

### manifest.yaml

```yaml
schema: uacr/adapter-manifest/v1
id: hermes                     # unique, lowercase, [a-z0-9-]
display_name: Hermes
description: Nous Research hermes-agent via its api_server platform
transport: http-sse            # http-sse | websocket | cli | custom
capabilities:
  streaming: true              # emits message.delta
  interrupt: true              # can abort a running turn
  approvals: true              # surfaces human-in-the-loop approval requests
  sessions: true               # supports resumable sessions
  progress_events: true        # emits tool.* lifecycle events
connection:                    # everything the adapter needs, discoverable defaults
  base_url: http://127.0.0.1:8642
  auth_env: HERMES_API_SERVER_KEY      # read from uacr config/env — never hardcode
health:
  endpoint: /health            # optional; used by the supervisor probe
routing:
  keywords: [hermes]           # phrases that force-route to this agent
  default: false               # exactly one adapter may set true
```

## 2. Runtime interface (Python, asyncio)

```python
class AgentAdapter(Protocol):
    # ── lifecycle ────────────────────────────────────────────────────────
    async def initialize(self, config: AdapterConfig, bus: EventPublisher) -> None:
        """Validate config, open clients, verify reachability. Raise
        AdapterInitError with a human-readable remedy if the agent is
        unreachable (e.g. 'Hermes api_server disabled — set API_SERVER_ENABLED
        in ~/.hermes/.env and restart hermes-gateway.service')."""

    async def shutdown(self) -> None:
        """Flush, close connections. Must be idempotent."""

    # ── sessions ─────────────────────────────────────────────────────────
    async def start_session(self, hint: SessionHint | None = None) -> SessionRef:
        """Create/attach an agent-side session; return an opaque SessionRef
        that the runtime persists and passes back on later calls."""

    # ── conversation ─────────────────────────────────────────────────────
    async def send_message(self, session: SessionRef, text: str,
                           meta: TurnMeta) -> TurnHandle:
        """Submit a user turn. MUST return fast (<1s): fire the request and
        return a handle; do not wait for completion."""

    def stream_response(self, handle: TurnHandle) -> AsyncIterator[UACREvent]:
        """Yield normalized UACREvents (see §3) until run.completed/failed/
        cancelled. The iterator owns reconnection for its transport."""

    # ── control ──────────────────────────────────────────────────────────
    async def interrupt(self, handle: TurnHandle, reason: str = "") -> bool:
        """Best-effort abort of the running turn. Return False if the agent
        cannot interrupt (runtime then just mutes narration)."""

    async def resolve_approval(self, approval_id: str, decision: bool,
                               note: str = "") -> None:
        """Answer a pending approval surfaced via agent.approval.request."""

    async def get_status(self) -> AdapterStatus:
        """Cheap health probe: {state: ok|degraded|unavailable, detail: str,
        latency_ms: float}. Called by the supervisor every 30s."""
```

Contract rules:

- **A1 — non-blocking**: no method other than `stream_response` iteration may block
  the event loop for more than ~1 s.
- **A2 — normalized events only**: adapters never publish raw agent payloads to the
  bus; they translate to the §3 vocabulary (raw payload may ride in `raw` for debugging).
- **A3 — crash containment**: any exception inside an adapter is caught by the host,
  published as `adapter.error`, and marks the adapter `degraded`. Retries use
  exponential backoff (1 s → 60 s cap).
- **A4 — read-only agents**: adapters must not write into the agent's home directory
  or codebase. Config the agent needs (keys, enablement) is documented as a manual
  user step in the manifest's `setup_notes`.
- **A5 — idempotent interrupt**: `interrupt()` on an already-finished turn is a no-op.

## 3. Normalized event vocabulary (UACREvent)

JSON envelope, one per line on the bus WS and in the JSONL log:

```json
{
  "v": 1,
  "id": "evt_01J...",             // ulid
  "ts": "2026-07-06T12:00:00.123Z",
  "source": "hermes",             // adapter id | "core" | "voice" | "router"
  "session": "uacr_sess_ab12",    // optional
  "turn": "turn_7f3e",            // optional
  "type": "agent.tool.started",   // see table
  "data": { },                    // type-specific
  "raw": { }                      // optional, adapter-native payload (debug only)
}
```

| type | data | emitted by |
|---|---|---|
| `voice.ptt.start` / `voice.ptt.stop` | `{}` / `{duration_ms}` | core |
| `voice.transcript.partial` / `.final` | `{text, confidence}` | core (STT) |
| `voice.speech.start` / `.stop` | `{text?}` / `{interrupted: bool}` | core (TTS) |
| `router.dispatch` | `{agent, session, reason}` | router |
| `agent.run.started` | `{}` | adapter |
| `agent.message.delta` | `{text}` | adapter |
| `agent.message.final` | `{text}` | adapter |
| `agent.tool.started` | `{tool, preview?}` | adapter |
| `agent.tool.completed` | `{tool, ok, preview?}` | adapter |
| `agent.progress` | `{note}` (free-form status/warning) | adapter |
| `agent.approval.request` | `{approval_id, summary, detail?}` | adapter |
| `agent.run.completed` | `{text}` (final assistant text) | adapter |
| `agent.run.failed` | `{error}` | adapter |
| `agent.run.cancelled` | `{reason}` | adapter |
| `adapter.status` / `adapter.error` | `{state, detail}` | host |

Mapping guidance for the two reference targets:

- **Hermes SSE → UACR**: `run.started→agent.run.started`, `message.delta→agent.message.delta`,
  `tool.started/completed→agent.tool.*`, `approval.request→agent.approval.request`,
  `run.completed→agent.run.completed` (final text from the run record),
  `run.failed/cancelled→agent.run.failed/cancelled`. `reasoning.available` → `agent.progress`
  (never voiced by default).
- **OpenClaw WS → UACR**: submit via `agent` (or `chat.send`) after `connect` handshake
  with `params.auth.token`; subscribe `sessions.messages.subscribe` for streaming deltas;
  `chat.abort`/`sessions.abort` for interrupt; `exec.approval.*` for approvals;
  `health` for status.

## 4. Conformance checklist (what "wired" means)

An adapter is accepted when all of these pass against the live agent:

1. `initialize()` succeeds, or fails with an actionable remedy string
2. `get_status()` returns `ok` in < 500 ms
3. Echo turn: `send_message("Reply with exactly: UACR-PING-OK")` yields
   `agent.run.started` → ≥1 `agent.message.*` → `agent.run.completed` containing
   `UACR-PING-OK`
4. Streaming: deltas arrive incrementally (not one final blob) when
   `capabilities.streaming: true`
5. Interrupt: a long turn ("count slowly to 1000") aborts within 3 s of `interrupt()`
   and ends with `agent.run.cancelled`
6. Crash containment: killing the agent process mid-turn produces `agent.run.failed`
   + `adapter.status: degraded`, and the daemon stays up
7. No writes occurred inside the agent's home directory (checksum spot-check)
