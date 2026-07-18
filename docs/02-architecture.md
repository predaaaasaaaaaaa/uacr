# UACR Architecture

Universal Agent Communication Runtime — architecture derived from discovered facts
(see `00-discovery-hermes.md`, `00-discovery-openclaw.md`, `01-environment-assessment.md`).

## Design position

UACR is **not an agent**. It is a persistent, local, voice-first interaction and
orchestration runtime that owns exactly four things:

1. **The user boundary** — push-to-talk capture, STT, TTS, interruption
2. **The event bus** — one normalized, observable stream of everything happening
3. **Routing** — deciding which agent a user turn goes to
4. **Adapters** — thin translators between the bus and each agent's native API

Agents (Hermes, OpenClaw, future ones) keep reasoning, planning, tools, and execution.
UACR never re-implements agent capabilities that already exist behind their APIs.

## Justified-by-discovery decisions

| Decision | Discovered fact that justifies it |
|---|---|
| Python 3.12 + asyncio, own venv inside `~/uacr/` | The exact voice stack (faster-whisper, sounddevice, edge-tts) is already proven working on this machine inside Hermes' venv; replicating it is zero-risk. Hermes/OpenClaw stay untouched. |
| Hotkey capture via X11 (pynput) | Session is X11/GNOME; user not in `input` group, so evdev is unavailable without config changes. X11 gives global press *and release* for KP_0 with no privileges. |
| STT = faster-whisper `base` int8, CPU | Installed & proven (Hermes venv, 1.2.1); 12 CPU threads; 4 GB VRAM already contended by llama-embed. |
| TTS = edge-tts primary, piper local fallback | Both are Hermes' own default/fallback pair; edge-tts 7.2.7 proven on this machine; piper needs no GPU. |
| Hermes adapter = HTTP + SSE against `api_server` (port 8642) | Complete runs API already exists in the running gateway: `POST /v1/runs`, SSE `/v1/runs/{id}/events`, `/stop`, approval endpoint. One env-var enablement required (user-performed). |
| OpenClaw adapter = WebSocket RPC on `ws://127.0.0.1:18789` | Live, token-authenticated gateway with `agent`, `chat.send/abort`, `sessions.messages.subscribe` for streaming, and `exec.approval.*` for HITL. Zero OpenClaw-side changes needed. |
| Runtime = systemd **user** service | Both existing gateways use exactly this pattern; `Linger=yes` already set. |
| Event bus exposed on `ws://127.0.0.1:7477` | Loopback WS mirrors how everything on this machine already talks; port chosen free (checked against 8081/8642/11434/18789/18791). |
| Keyword routing first, local-LLM routing opt-in | Ollama qwen3:8b exists but is 8.9 GB on a 7 GiB-RAM machine — unsafe as an always-on dependency. |

## Component diagram

```
                                  ~/uacr/  (everything lives here)
┌───────────────────────────────────────────────────────────────────────────────┐
│                              UACR DAEMON  (uacrd)                             │
│                       systemd user unit: uacr.service                        │
│                                                                               │
│  ┌─────────────┐   ┌──────────────┐   ┌─────────────┐   ┌────────────────┐   │
│  │  HOTKEY      │   │  AUDIO IN    │   │   STT       │   │   ROUTER       │   │
│  │  listener    │──▶│  capture     │──▶│  faster-    │──▶│ rules → agent  │   │
│  │ (X11/pynput, │   │ (sounddevice │   │  whisper    │   │ (keyword now,  │   │
│  │  KP_0 hold)  │   │  ← PipeWire) │   │  base/int8  │   │  LLM opt-in)   │   │
│  └─────────────┘   └──────────────┘   └─────────────┘   └───────┬────────┘   │
│         │                                                        │            │
│         │ press/release/interrupt                                ▼            │
│  ┌──────┴────────────────────────────────────────────────────────────────┐   │
│  │                        EVENT BUS  (asyncio pub/sub)                   │   │
│  │      normalized UACREvent stream · ring buffer · ws://127.0.0.1:7477  │   │
│  └──────┬────────────────────┬───────────────────────────┬───────────────┘   │
│         │                    │                           │                    │
│         ▼                    ▼                           ▼                    │
│  ┌─────────────┐   ┌──────────────────┐   ┌───────────────────────┐          │
│  │  TTS OUT    │   │  SESSION MGR     │   │   ADAPTER HOST        │          │
│  │ edge-tts /  │   │ SQLite state,    │   │ loads adapters/<id>/  │          │
│  │ piper →     │   │ turn history,    │   │ manifest.yaml +       │          │
│  │ PipeWire    │   │ per-agent map    │   │ adapter.py (plugins)  │          │
│  │ (interrupt- │   └──────────────────┘   └──────┬──────┬─────────┘          │
│  │  ible queue)│                                 │      │                    │
│  └─────────────┘                                 │      │                    │
└──────────────────────────────────────────────────┼──────┼────────────────────┘
                                                   │      │
                             HTTP + SSE (loopback) │      │ WebSocket RPC (loopback)
                                                   ▼      ▼
                              ┌────────────────────────┐ ┌──────────────────────────┐
                              │ HERMES  (read-only)    │ │ OPENCLAW  (read-only)    │
                              │ gateway PID, port 8642 │ │ gateway ws://:18789      │
                              │ POST /v1/runs          │ │ connect{auth.token}      │
                              │ GET  /v1/runs/../events│ │ agent / chat.send        │
                              │ POST /v1/runs/../stop  │ │ chat.abort               │
                              │ /v1/runs/../approval   │ │ sessions.messages.subscr.│
                              └────────────────────────┘ │ exec.approval.*          │
                                                         └──────────────────────────┘
Observers (same bus, later phases):  TUI dashboard · desktop notifications (D-Bus) ·
Tailscale-remote client · additional adapters (any future agent)
```

## Data flow — one voice turn (push-to-talk)

```
 USER                UACRD                                           AGENT
  │  hold KP_0         │                                               │
  ├───────────────────▶│ hotkey.press → event: ptt.start               │
  │                    │ audio capture begins (16 kHz mono stream)     │
  │                    │ earcon "listening" (optional beep)            │
  │  speak…            │ (if TTS is playing → immediately pause/duck)  │
  │  release KP_0      │                                               │
  ├───────────────────▶│ hotkey.release → event: ptt.stop              │
  │                    │ STT finalize → event: transcript.final        │
  │                    │ ROUTER: transcript → agent id + session key   │
  │                    │ ADAPTER.send_message(session, text) ─────────▶│ run starts
  │                    │                                               │
  │                    │ ◀───────── stream_response() events ──────────┤
  │                    │   agent.run.started                           │
  │  "Working on it…"  │   agent.tool.started("Bash", preview)  ──▶ progress
  │  (spoken digests)  │   agent.message.delta("…")                    │ narration
  │                    │   agent.tool.completed                        │ policy
  │                    │   agent.run.completed(final_text)             │
  │                    │ TTS: speak final_text (sentence-streamed)     │
  │ ◀──────────────────┤ event: speech.playing / speech.done           │
  │                    │                                               │
  │  hold KP_0 again   │ barge-in: TTS stops < 100 ms; new capture     │
  │  "stop that task"  │ ROUTER intent=interrupt → ADAPTER.interrupt()─▶ stop/abort
```

## Data flow — agent-initiated progress (no user turn)

```
 AGENT (async task)          ADAPTER                    BUS               OUTPUTS
 tool.started ─────────────▶ normalize to UACREvent ──▶ publish ──▶ narration policy
 approval.request ─────────▶ agent.approval.request ──▶ publish ──▶ TTS: "Hermes asks
                                                                    permission to run X.
 user says "approve" ◀── PTT turn routed as approval ◀───────────── Say approve or deny."
 ADAPTER resolves: Hermes POST /v1/runs/{id}/approval
                   OpenClaw exec.approval.resolve
```

### Narration policy (progress → speech without spam)

Raw event streams are far too chatty to voice. The bus feeds a **narration governor**:

- `run.started` → one short earcon or "On it."
- `tool.started` → spoken only if the run has been silent > N seconds (default 20 s):
  "Still working — running a shell command."
- `message.delta` → buffered; only the **final** message is spoken in full
  (sentence-by-sentence streaming into TTS as deltas accumulate)
- `run.failed` / `approval.request` → always spoken immediately
- Everything, always, in full detail → bus WS for dashboards/logs (voice is lossy,
  the bus is lossless)

## Session model

- UACR key: `(agent_id, uacr_session_id)` stored in SQLite (`state/uacr.db`)
- Hermes mapping: `X-Hermes-Session-Id` header (chat) / run session param — Hermes
  persists its own history; UACR stores only the mapping + transcript log
- OpenClaw mapping: gateway session key via `--session-id` semantics (`sessions.send`)
- One **active voice session per agent**; "switch to openclaw" / "talk to hermes" are
  router-reserved phrases that change the active target

## Interruption model (hard requirement, three layers)

1. **Playback**: TTS queue is always cancellable mid-utterance (sounddevice stream stop)
2. **Capture**: PTT press during playback = barge-in (pause TTS, record)
3. **Agent**: router-detected stop intents call `Adapter.interrupt()` →
   Hermes `POST /v1/runs/{id}/stop`; OpenClaw `chat.abort` / `sessions.abort`

## Observability

- Every UACREvent appended to `logs/events-YYYYMMDD.jsonl` (rotating)
- Bus replay: last 500 events kept in a ring buffer, served to new WS observers on connect
- `GET http://127.0.0.1:7477/health` — liveness + per-adapter status (mirrors the
  `/health` convention both discovered gateways use)

## What UACR deliberately does NOT do

- No tool execution, no shell access, no model calls for answering (agents do that)
- No modification of Hermes/OpenClaw installs — adapters speak only their public APIs
- No cloud dependency for the core loop (edge-tts is the one network component and has
  a local piper fallback)
- No always-on wake word in phase 1 (PTT only; OpenClaw's `voicewake` shows the concept
  is available later — see roadmap)
