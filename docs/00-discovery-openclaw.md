# Discovery Report — OpenClaw

> All facts below were read directly from the machine on 2026-07-06. OpenClaw was treated
> strictly read-only. No file inside `~/.openclaw/` was modified.

## Identity

| Fact | Value |
|---|---|
| Product | OpenClaw |
| Version | **2026.4.15 (041266a)** (service unit says 2026.4.10 — installed binary is newer) |
| Language | Node.js (v22 host runtime) |
| Install | npm global: `~/.npm-global/lib/node_modules/openclaw/` (bundled `dist/`, no readable src tree) |
| CLI | `~/.npm-global/bin/openclaw` → `openclaw.mjs` |
| Home dir | `~/.openclaw/` (config `openclaw.json`, workspace, sessions, credentials, skills, subagents, telegram state) |
| Running processes | PID 2099 `openclaw` (CLI shim), PID 2339 `openclaw-gateway` (~780 MB RSS) |
| Service | systemd **user** unit `openclaw-gateway.service` (enabled, `Restart=always`) — `node .../dist/entry.js gateway --port 18789` |
| Primary model | `minimax/MiniMax-M3` (same MiniMax Anthropic-compatible endpoint as Hermes) |
| Notable env | `LLAMA_SERVER_BASE_URL=http://127.0.0.1:8081/v1` injected in the unit (embeddings for memory-core plugin) |

## Network surfaces (observed listening)

| Port | Bind | What |
|---|---|---|
| **18789** | 127.0.0.1 (+ ::1) | **WebSocket Gateway (primary API)** — also serves the "OpenClaw Control" dashboard UI over HTTP on the same port |
| **18791** | 127.0.0.1 | Browser control server (`DEFAULT_BROWSER_CONTROL_PORT` in `dist/port-defaults-*.js`); returns 401 without token |

Gateway config (`~/.openclaw/openclaw.json`): `gateway.mode: local`, `port: 18789`,
`bind: loopback`, `auth.mode: token` (token value present in the file — UACR's adapter
reads it from there or from `OPENCLAW_GATEWAY_TOKEN`).

## Gateway RPC API (primary UACR integration point)

Transport: WebSocket at `ws://127.0.0.1:18789`. Handshake: a `connect` request whose
`params.auth.token` must carry the shared token (per CLI help: *"Shared token required
in connect.params.auth.token"*). Operator scopes govern method access
(`dist/method-scopes-D3xbsVVt.js`): `operator.read`, `operator.write`, `operator.admin`,
`operator.approvals`, `operator.pairing`. The CLI connects with all scopes by default.

Method catalog (extracted verbatim from `method-scopes-D3xbsVVt.js`):

- **READ**: `health`, `status`, `channels.status`, `logs.tail`, `tts.status`,
  `tts.providers`, `models.list`, `agents.list`, `agent.identity.get`, `skills.status`,
  `voicewake.get`, `sessions.list/get/preview/resolve`, `sessions.subscribe`,
  **`sessions.messages.subscribe`** (live message stream), `sessions.usage*`,
  `cron.list/status/runs`, `chat.history`, `config.get`, `talk.config`, `node.list`,
  `node.describe`, `system-presence`, `last-heartbeat`
- **WRITE**: **`agent`** (run a turn), **`agent.wait`**, `wake`, `send`, `poll`,
  **`chat.send`**, **`chat.abort`**, `sessions.create/send/steer/abort`,
  **`talk.mode`**, **`talk.speak`**, `tts.enable/disable/convert/setProvider`,
  **`voicewake.set`**, `node.invoke`, `message.action`, `push.test`
- **ADMIN**: `agents.create/update/delete`, `skills.install/update`, `cron.add/update/remove/run`,
  `sessions.patch/reset/delete/compact`, `chat.inject`, `config.apply/patch` (reserved scope),
  `connect`, `secrets.resolve`, `web.login.start/wait`
- **APPROVALS**: `exec.approval.get/list/request/waitDecision/resolve`,
  `plugin.approval.*` — programmatic human-in-the-loop for exec approvals
- **NODE role** (satellite device protocol): `node.invoke.result`, `node.event`,
  `node.pending.drain/pull/ack`, `node.canvas.capability.refresh`, `skills.bins`

Additional event/method strings observed in bundles: `audio.transcription`,
`call.initiated/ringing/answered/speech/ended` (voice-call plugin surface),
`response.create/completed/failed`, `sessions.changed`.

### CLI equivalents (fallback transport, no WS client needed)

- `openclaw agent --message "..." [--agent id] [--session-id id] [--deliver] --json` — one agent turn via the gateway
- `openclaw gateway call <method> [--params json]` — generic RPC caller
- `openclaw health --json`, `openclaw gateway status`, `openclaw logs`
- `openclaw dashboard` — opens Control UI with the current token

## Voice-relevant built-ins (discovered, reusable concepts)

- **`talk.mode` / `talk.speak` / `talk.config`** — a "talk" interaction mode exists in the gateway
- **`voicewake.get/set`** — wake-word configuration surface
- **TTS subsystem**: `messages.tts` in `openclaw.json` is configured with
  `auto: "always"`, provider `microsoft` (Edge voices), voice `en-US-GuyNeural`, MP3 output —
  OpenClaw already voices its replies on chat channels
- `audio.transcription` string present (inbound voice-note transcription path)

## Other extension points

- **Plugins**: `plugins.entries` in config (`minimax`, `firecrawl`, `memory-core` active);
  plugin SDK shipped at `dist/plugin-sdk/` (typed `.d.ts` files); plugins can register
  gateway methods (`gatewayMethodScopes` seen in the scope resolver)
- **Skills**: `~/.openclaw/skills/` (currently `mmx-cli`, `paperclip`) + bundled skills in the npm package
- **Hooks**: `openclaw hooks` — internal agent hooks
- **Webhooks**: `openclaw webhooks` (currently only Gmail Pub/Sub helper)
- **ACP**: `openclaw acp` — Agent Control Protocol tooling (IDE-style external agent control)
- **Node hosts**: `openclaw node` — headless satellite processes that pair with the gateway
  over the node role protocol; **an alternative deep-integration path for UACR**
  (register UACR as a paired node/device rather than a plain operator client)
- **Channels**: telegram enabled (bot `Titanic_this_bot`, currently not running); dozens of
  channel types compiled in (discord, signal, slack, whatsapp, imessage, matrix, …)

## Constraints

- OpenClaw is **read-only** for UACR. Integration uses the WS gateway with the existing
  token — zero OpenClaw-side changes required (unlike Hermes, whose API needs enabling).
- `tools.exec.security: full` — the agent has full machine access; UACR must treat
  OpenClaw responses/actions as privileged operations and surface approvals
  (`exec.approval.*`) to the user by voice.
- The gateway process is memory-heavy (~780 MB) on a 7 GiB machine — UACR must stay lean.
