# Discovery Report — Hermes

> All facts below were read directly from the machine on 2026-07-06. Hermes was treated
> strictly read-only. No file inside `~/.hermes/` was modified.

## Identity

| Fact | Value |
|---|---|
| Product | `hermes-agent` (Nous Research) |
| Version | **0.17.0** (editable install) |
| Language | Python (venv: `~/.hermes/hermes-agent/venv`, Python 3.x) |
| Home dir | `~/.hermes/` |
| Source repo | `~/.hermes/hermes-agent/` (full source, editable pip install) |
| Running process | PID 2097 — `venv/bin/python -m hermes_cli.main gateway run` |
| Service | systemd **user** unit `hermes-gateway.service` (enabled, `Restart=always`, `WantedBy=default.target`, user has `Linger=yes`) |
| Reload signal | `ExecReload=/bin/kill -USR1 $MAINPID` |
| Primary model | `MiniMax-M3` via `https://api.minimax.io/anthropic` (fallback: `xai-oauth` / grok-4.3) |

## Runtime state (observed)

- `~/.hermes/gateway_state.json`: `gateway_state: "running"`, platforms:
  - `telegram`: **connected**
  - `api_server`: **disconnected** (present but not enabled)
- State DB: `~/.hermes/state.db` (SQLite, ~184 MB, WAL mode)
- Sessions dir: `~/.hermes/sessions/`; skills: `~/.hermes/skills/` (35+ skill folders)
- Config: `~/.hermes/config.yaml` (v29), secrets in `~/.hermes/.env` (359 lines)

## Integration surfaces (extension points)

### 1. `api_server` platform — **the primary UACR integration point**

File: `hermes-agent/gateway/platforms/api_server.py`.
An OpenAI-compatible HTTP server hosted *inside the already-running gateway process*.

- Default bind: `127.0.0.1:8642`
- Enabled via env in `~/.hermes/.env`: `API_SERVER_ENABLED=true` and/or `API_SERVER_KEY=<key>`
  (checked in `gateway/config.py:1525-1534`; also `API_SERVER_PORT`, `API_SERVER_HOST`,
  `API_SERVER_CORS_ORIGINS`). **Currently NOT enabled** — this is the single manual step
  the user must perform for UACR's Hermes adapter to work.
- Endpoints (verbatim from the module docstring):
  - `POST /v1/chat/completions` — OpenAI format; session continuity via `X-Hermes-Session-Id` header
  - `POST /v1/responses`, `GET/DELETE /v1/responses/{id}` — OpenAI Responses API, stateful
  - `GET /v1/models`, `GET /v1/capabilities`
  - `GET/POST /api/sessions`, `GET/PATCH/DELETE /api/sessions/{id}`,
    `GET /api/sessions/{id}/messages`, `POST /api/sessions/{id}/fork`,
    `POST /api/sessions/{id}/chat[/stream]`
  - **`POST /v1/runs`** — start a run, returns `run_id` immediately (HTTP 202)
  - **`GET /v1/runs/{run_id}/events`** — **SSE stream of structured lifecycle events**
  - `GET /v1/runs/{run_id}` — poll run status
  - `POST /v1/runs/{run_id}/approval` — resolve pending approval
  - **`POST /v1/runs/{run_id}/stop`** — interrupt a running agent
  - `GET /health`, `GET /health/detailed`
- Auth: `Authorization: Bearer $API_SERVER_KEY`

**SSE event vocabulary** (extracted from `api_server.py` string constants):
`run.started`, `message.started`, `message.delta`, `reasoning.available`,
`tool.started`, `tool.completed`, `approval.request`, `approval.responded`,
`run.stopping`, `run.cancelled`, `run.completed`, `run.failed`.
This maps 1:1 onto UACR's progress-narration needs.

### 2. Relay connector contract (experimental, WebSocket)

Files: `gateway/relay/{transport,ws_transport,adapter,descriptor,auth}.py`,
doc: `hermes-agent/docs/relay-connector-contract.md`.
The gateway **dials out** to a connector's WS endpoint and speaks newline-delimited
JSON frames: `hello`, `descriptor`, `inbound`, `outbound`, `outbound_result`,
`interrupt`, `interrupt_inbound`. A `CapabilityDescriptor` handshake advertises
platform capabilities (streaming, edit support, max length, markdown dialect).
Marked EXPERIMENTAL — schema may change. Viable *future* alternative to the HTTP API
(UACR would act as a "platform connector", appearing to Hermes as a chat platform).

### 3. Webhook platform

`gateway/platforms/webhook.py` exists as a simpler inbound HTTP path (not inspected deeply).

## Voice stack already inside Hermes (reference implementations)

| Module | What it does |
|---|---|
| `tools/voice_mode.py` | Push-to-talk + continuous-VAD mic capture via `sounddevice`, WAV encode, playback. Lazy audio imports for headless safety. |
| `tools/transcription_tools.py` | STT dispatch: **local faster-whisper (default, `base` model)**, groq, openai, mistral, xai, elevenlabs. |
| `tools/tts_tool.py` | TTS providers: **Edge TTS (default, free)**, ElevenLabs, OpenAI, MiniMax, Mistral, Gemini, xAI, NeuTTS, KittenTTS, **Piper (local)**, plus user-defined `type: command` providers. Outputs Opus/MP3, ffmpeg used for transcode. |
| `hermes_cli/voice.py` | Wires the above behind JSON-RPC handlers `voice.record`, `voice.toggle`, `voice.tts` for the TUI; PTT key normalization (`voice.record_key`, default `ctrl+b`). |

Installed in the Hermes venv (verified via pip): `faster-whisper 1.2.1`,
`openai-whisper 20250625`, `sounddevice 0.5.5`, `edge-tts 7.2.7`, `numpy 2.4.3`,
`websockets 15.0.1`, `aiohttp 3.13.4`.

Config (`~/.hermes/config.yaml`):
- `stt.enabled: true`, `stt.provider: local`, `stt.local.model: base`
- `tts.provider: edge`, voice `en-US-AriaNeural`; `tts.piper.voice: en_US-lessac-medium`
- `voice.record_key: ctrl+b`, `max_recording_seconds: 120`, `silence_threshold: 200`, `silence_duration: 3.0`

**Implication for UACR:** the exact STT/TTS engines UACR needs are already proven to
work on this machine. UACR should replicate the pattern (faster-whisper + edge-tts/piper)
in its own venv rather than importing Hermes' venv, keeping Hermes untouched.

## Constraints

- Hermes is **read-only** for UACR. The only user-performed change required:
  add `API_SERVER_ENABLED` + `API_SERVER_KEY` to `~/.hermes/.env` and restart
  `hermes-gateway.service` (documented in the roadmap as a manual prerequisite).
- `display.streaming: false` globally but `platforms.telegram.streaming: true` — the
  api_server SSE path streams regardless (it has its own consumer).
- Gateway `max_turns: 120`, `gateway_timeout: 1800s` — long-running tasks are expected.
