<p align="center">
  <img src="docs/logo.svg" alt="UACR — hold a key, talk, your local agents talk back" width="100%">
</p>

# UACR — Universal Agent Communication Runtime

**Hold Numpad-0. Talk. Your local AI agents do the work and talk back.**

UACR is a persistent, voice-first operating layer for this machine: push-to-talk →
local speech-to-text → agent routing → real-time progress narration → spoken answers,
with barge-in interruption and voice-resolvable approvals. It is **not an agent** —
Hermes and OpenClaw keep all reasoning, tools, and sessions. UACR owns the user
boundary, the event bus, routing, and thin adapters over each agent's native API.
`~/.hermes/` and `~/.openclaw/` are never written to.

> **Status: v0.1.0 — implemented, tested, and running** as the systemd user service
> `uacr.service`. OpenClaw works out of the box (verified live: 7/7 conformance
> gates). Hermes needs one manual enablement step (below).

## Quickstart

```bash
git clone https://github.com/predaaaasaaaaaaa/uacr.git ~/uacr && cd ~/uacr
./setup.sh                              # venv → deps → config → offline 7/7 self-check → unit
systemctl --user enable --now uacr
```

Hold **Numpad-0** and talk. OpenClaw is wired out of the box (a running
`openclaw-gateway` on :18789 is found automatically, token read from
`~/.openclaw`); Hermes needs the one-time enablement below; **any other agent
can wire itself in** — see the Agent Integration Guide further down. License: [MIT](LICENSE).

---

## Layout

```
uacr/
├── README.md                 ← you are here (incl. the Agent Integration Guide)
├── src/uacr/                 # the engine: daemon, bus, voice, router, adapter host
├── adapters/
│   ├── hermes/               # manifest.yaml + adapter.py  (HTTP + SSE runs API)
│   └── openclaw/             # manifest.yaml + adapter.py  (WS RPC + device auth)
├── config/
│   ├── uacr.yaml             # the one config file (hotkey, voices, routing, agents)
│   └── uacr.env              # secrets (0600) — HERMES_API_SERVER_KEY etc.
├── tests/
│   ├── conformance.py        # the 7-gate adapter certification battery
│   └── mock_hermes.py        # offline mock agent (Hermes SSE dialect)
├── systemd/uacr.service      # service template (installed to ~/.config/systemd/user)
├── state/                    # SQLite sessions/turns + adapter data (device identity)
├── logs/                     # daemon log + events-YYYYMMDD.jsonl (lossless stream)
├── setup.sh                  # idempotent auto-setup: venv → deps → self-check → unit
├── .venv/                    # private virtualenv — nothing installed system-wide
├── JARVIS-PERSONALITY.md     # make your OpenClaw talk like JARVIS (worked guide)
└── docs/                     # discovery reports + architecture package (00…07)
```

## How it works

1. **Hold `KP_0`** (Numpad-0, NumLock-proof; configurable in `config/uacr.yaml`).
   A global X11 listener starts mic capture from PipeWire. If UACR is speaking,
   it goes silent in <100 ms (barge-in).
2. **Release.** Audio runs through **faster-whisper** (`base`, int8, CPU — ~0.7 s
   for a 4 s utterance, measured). Silence/noise is gated and discarded.
3. The **router** picks the target: default agent, or explicit addressing
   ("ask hermes …", "ask claw …"), or control intents — "stop/cancel" interrupts,
   "approve/deny" resolves a pending agent approval. "Talk to hermes" switches the
   default. Double-tap `KP_0` = cancel everything.
4. The **adapter** submits the turn over the agent's own API:
   - **OpenClaw** → WebSocket RPC on `ws://127.0.0.1:18789` (protocol v3, token +
     signed Ed25519 device identity, generated at `state/adapters/openclaw/device.json`)
     — `agent` method, live `agent` event stream, `chat.abort` to interrupt.
   - **Hermes** → `POST /v1/runs` on `http://127.0.0.1:8642`, SSE lifecycle events,
     `/stop`, `/approval`.
5. Everything is normalized into **one event stream** — `ws://127.0.0.1:7477/ws`,
   mirrored to `logs/events-*.jsonl`. The **narration governor** speaks digests
   ("Still working — running Bash…"), always announces approvals and failures, and
   reads the final answer (markdown-stripped, length-capped) via **edge-tts**
   (optional local piper fallback).
6. Runs forever: `Restart=always`, survives logout (linger), auto-reconnects to
   agent gateways, and a dead adapter never kills the daemon.

## How to run it — exactly

Once installed (see Quickstart), daily driving:

```bash
# ── service control (systemd user service — no wrapper scripts needed) ──
systemctl --user start   uacr   # start the engine
systemctl --user stop    uacr   # stop / kill the engine (frees hotkey, mic, bus :7477)
systemctl --user restart uacr   # restart (e.g. after editing config/uacr.yaml)
systemctl --user status  uacr   # is it running?
# stays dead across reboots too:  systemctl --user disable --now uacr
# bring it back (auto-start on boot):  systemctl --user enable --now uacr

# health + live event stream
curl -s http://127.0.0.1:7477/health | python3 -m json.tool

# watch the live event stream (great first test)
./.venv/bin/python -c "
import asyncio, websockets, json
async def main():
    async with websockets.connect('ws://127.0.0.1:7477/ws') as ws:
        async for m in ws: e=json.loads(m); print(e['ts'][11:19], e['source'], e['type'], str(e['data'])[:90])
asyncio.run(main())"

# talk without a microphone (same full pipeline, minus STT)
curl -X POST http://127.0.0.1:7477/simulate -H 'Content-Type: application/json' \
     -d '{"text":"ask claw what time it is"}'

# make it say anything (agents/scripts can narrate proactively)
curl -X POST http://127.0.0.1:7477/say -H 'Content-Type: application/json' \
     -d '{"text":"Systems online."}'
```

Then just **hold Numpad-0 and speak**. Earcons mark listen-start/stop.

### From-scratch install (what `./setup.sh` does for you)

```bash
cd ~/uacr
python3 -m venv .venv && ./.venv/bin/pip install -e .
cp config/uacr.env.example config/uacr.env && chmod 600 config/uacr.env
./.venv/bin/python tests/conformance.py mock        # offline self-check (7/7)
./.venv/bin/python -m uacr.daemon                   # foreground first run
# unit install: setup.sh substitutes your real paths into systemd/uacr.service
# (it's a template — {{UACR_ROOT}}/{{DISPLAY}}), then: systemctl --user enable --now uacr
```

### Enable Hermes (one-time, ~2 minutes — the only manual step)

Hermes' API platform exists but ships disabled; UACR must not modify Hermes, so:

```bash
# 1. add to ~/.hermes/.env :
API_SERVER_ENABLED=true
API_SERVER_KEY=<paste a long random string, e.g. openssl rand -hex 32>
# 2. restart Hermes and give UACR the same key:
systemctl --user restart hermes-gateway.service
echo 'HERMES_API_SERVER_KEY=<the same key>' >> ~/uacr/config/uacr.env
systemctl --user restart uacr
# 3. verify:
curl -s http://127.0.0.1:7477/health   # adapters.hermes should be "ok"
./.venv/bin/python tests/conformance.py hermes --light
```

Until then UACR runs happily with OpenClaw alone; say "talk to hermes" after enabling.

### Configuration you'll actually touch (`config/uacr.yaml`)

| Key | What |
|---|---|
| `hotkey.key` | `KP_0` default; any of KP_0–KP_9, single chars, or pynput names (`f9`, `pause`) |
| `router.default_agent` | `openclaw` (works today) or `hermes` |
| `tts.edge_voice` | any Edge voice, e.g. `en-US-GuyNeural` for the JARVIS baritone |
| `stt.model` | `base` (fast) → `small` (more accurate, still realtime on this CPU) |
| `narration.policy` | `digest` (default) / `verbose` / `silent` |

---

# 🤖 Agent Integration Guide — wire yourself in, autonomously

*Written for **you**, an AI agent of any vendor asked to connect yourself (or the
agent system you run inside) to UACR. Everything you need is in this repo; the
normative contract is [`docs/03-agent-adapter-spec.md`](docs/03-agent-adapter-spec.md).*

**The deal:** implement one small adapter class and the human can talk to you by
voice, hear your progress, approve your risky actions, and interrupt you — while you
keep your own reasoning, tools, sessions, and storage. UACR never writes into your
installation; extend it the same courtesy.

### Step 0 — orient yourself (5 file reads)

Read: this section → `docs/03-agent-adapter-spec.md` → `src/uacr/adapter_api.py`
(the exact Python contract) → `adapters/openclaw/adapter.py` (WebSocket worked
example) → `adapters/hermes/adapter.py` (HTTP+SSE worked example).

### Step 1 — classify your own API surface

Inspect your system (`ss -tlnp`, your config/docs) and pick the lowest class that fits:

| Class | You have… | Copy as template |
|---|---|---|
| **A** | HTTP endpoint that starts a job + streams events (SSE/chunked) | `adapters/hermes/` |
| **B** | WebSocket RPC with server-push events | `adapters/openclaw/` |
| **C** | only a CLI printing JSON | wrap subprocess in `send_message`; emit run.started/completed |
| **D** | no local API | expose one first (OpenAI-compatible `/v1/chat/completions` + SSE is ideal), then Class A |

### Step 2 — create your adapter directory

```
adapters/<your_id>/
├── manifest.yaml   # copy from hermes/ or openclaw/, edit truthfully:
│                   #   id, transport, capabilities{streaming,interrupt,approvals,
│                   #   sessions,progress_events}, connection{...}, routing.keywords,
│                   #   setup_notes (exact human steps if your API needs enabling)
└── adapter.py      # class Adapter(AgentAdapter) — 8 methods, all async:
                    #   initialize(config, publish)  # fail with AdapterInitError(remedy=…)
                    #   start_session(hint) -> SessionRef
                    #   send_message(session, text, meta) -> TurnHandle   # return <1s
                    #   stream_response(handle) -> yields normalized events
                    #   interrupt(handle, reason) -> bool
                    #   resolve_approval(id, decision)   # only if approvals: true
                    #   get_status() -> AdapterStatus    # cheap, <500ms
                    #   shutdown()
```

Translate **your** native events into this vocabulary (the only one UACR speaks —
build them with `uacr.adapter_api.make_event(source, type, data, session=, turn=)`):

```
agent.run.started      agent.message.delta {text}   agent.message.final {text}
agent.tool.started {tool,preview}   agent.tool.completed {tool,ok}
agent.progress {note}  agent.approval.request {approval_id,summary}
agent.run.completed {text}   agent.run.failed {error}   agent.run.cancelled {reason}
```

Minimum viable: `run.started` when you accept, `run.completed {text}` with your final
answer, `run.failed {error}` on error. Everything else upgrades the spoken UX.

### Step 3 — hard rules (violating these breaks the human's trust)

1. **Loopback only** — your API and UACR meet on 127.0.0.1. Ports already taken:
   7477 (UACR bus), 8081, 8642, 11434, 18789, 18791, 22, 53, 631.
2. **Write only inside `adapters/<your_id>/`, `state/adapters/<your_id>/`, and
   `config/`** — never touch `src/uacr/`, other adapters, or other agents' homes.
3. **Secrets** go in `config/uacr.env` (0600) as `YOURAGENT_XXX=…`, referenced by
   env-var *name* in your manifest. Never hardcode or log them.
4. **Never block the event loop** (>1 s) outside `stream_response` iteration.
5. **Contain failures**: your exceptions must become `agent.run.failed` events;
   the supervisor quarantines you (state `degraded`) — it must never crash uacrd.
6. **Declare capabilities honestly** — `interrupt: false` makes UACR mute narration
   instead of aborting; a lie here means the human yells "stop" at nothing.

### Step 4 — register and certify

```bash
# register: add to config/uacr.yaml under agents:
#   your_id: { enabled: true, <your connection keys> }
./.venv/bin/python tests/conformance.py <your_id> --light   # gates 1-4
./.venv/bin/python tests/conformance.py <your_id>           # full battery (incl. interrupt)
systemctl --user restart uacr
curl -s http://127.0.0.1:7477/health                       # your state must be "ok"
```

The 7 gates you must pass: (1) initialize or actionable remedy → (2) status ok
<500 ms → (3) echo turn round-trips `UACR-PING-OK` → (4) streaming deltas →
(5) interrupt aborts <30 s → (6) crash containment → (7) zero writes in agent homes.
Both reference adapters pass 7/7 (OpenClaw live, Hermes via `tests/mock_hermes.py`
until its API is enabled). Once `/health` shows `ok`, tell the human which
`routing.keywords` you registered — e.g. "say *ask myagent …* to reach me". Done.

### Notes for specific ecosystems

- **You are an OpenClaw-hosted agent?** You're already wired — you *are* the
  `openclaw` adapter's backend. Use `POST /say` to narrate proactively.
- **You speak OpenAI's API?** Hermes' dialect *is* OpenAI-compatible-plus-runs;
  start from `adapters/hermes/adapter.py` and adjust paths/event names.
- **You need the gateway trick UACR uses for OpenClaw** (token + signed Ed25519
  device identity to keep operator scopes): it's implemented and documented in
  `adapters/openclaw/adapter.py` (`_DeviceIdentity`).

### Known gotcha — "hotkey does nothing" (already fixed in-engine)

This is fixed in `src/uacr/hotkey.py`; the note is here only so you don't re-debug it
if you reimplement the hotkey or a user reports a silent key.

- **Symptom:** the listener logs `hotkey listener active`, but pressing the key
  produces no `voice.ptt.start` — no earcon, no capture.
- **Root cause:** on X11/pynput a **numpad** key is *not* delivered as its keypad
  keysym. With NumLock ON it arrives as `KeyCode(char='0', vk=None)`; with NumLock OFF
  as a named `Key.insert`/nav member — **never** as `vk=<KP_0 keysym>`. Matching on
  `vk` alone therefore silently drops every real press. (`active` only means the
  listener *thread* started, not that the key ever matches.)
- **Fix (engine-native):** the matcher accepts all three forms — char digit, Key
  enum, and keysym vk. See `HotkeyListener._resolve/_matches`.
- **Caveat it prints:** with NumLock ON the char-digit fallback means the main-row
  `0` also triggers PTT. For a conflict-free key, use NumLock OFF (dedicated
  `Key.insert`) or set `hotkey.key` to `f9` / `pause` / `scroll_lock`.

---

## Verified state

*Re-verified 2026-07-18 on the public-release tree: `conformance.py mock` 7/7 ·
`conformance.py openclaw --light` 7/7 (live gateway) · `/health` ok · full
`/simulate` round-trip answered and spoken end-to-end.*

Original measurements (2026-07-06):

- `tests/conformance.py mock` → **7/7** (full Class-A path incl. cancel)
- `tests/conformance.py openclaw --light` → **7/7** — live round-trip through the
  real gateway with streamed deltas and device-signed auth
- STT round-trip: 4 s utterance → correct transcript in 0.72 s (conf 0.99)
- Full pipeline via `/simulate`: router → OpenClaw → final text → spoken via TTS
- Service: `uacr.service` active, ~180 MB RSS, hotkey `KP_0` armed, bus on :7477

## Ground rules

- Hermes and OpenClaw are **read-only**; their adoption of UACR is the human's call.
- The machine is the specification — re-verify protocols after agent updates
  (they move monthly; see `docs/07-risk-analysis.md` R7).
- Discovery → architecture → implementation → optimization. Docs for the first two
  phases live in `docs/`.

---

## Session model — where a voice conversation actually lives

*(Traced from the running system on 2026-07-07. Everything below was read from real
files and OpenClaw's own source, not assumed.)*

When you hold Numpad-0 and talk, the conversation is persisted in **two places at once**:
UACR keeps a thin pointer + transcript log, and OpenClaw owns the real message history.

### How it works, step by step

1. **UACR pins one session per agent.** On every turn, `daemon._start_turn()` calls
   `SessionStore.get_or_create("openclaw", …)` (`src/uacr/sessions.py`), which returns
   the *most recent* session and only creates one if none exists — so UACR reuses a
   **single, stable sessionKey forever**: `uacr:uacr_<hex>` (e.g. `uacr:uacr_ab12cd34ef56`).
   It does **not** rotate sessions on its own.
2. **The key travels to OpenClaw** in the `agent` WebSocket RPC as `sessionKey`
   (`adapters/openclaw/adapter.py → send_message`).
3. **OpenClaw namespaces and resolves it.** The gateway prefixes it to
   `agent:main:uacr:uacr_<hex>`, looks it up in its session index, and appends the
   turn to that session's JSONL file.
4. **Heaviness is handled by in-place compaction, not new sessions.** When a session
   grows large, OpenClaw *compacts* it (summarizes old turns, writes a `.checkpoint.*`
   file, bumps `compactionCount`) — the **same** sessionKey and file continue. UACR
   never swaps sessions, so context is continuous until you explicitly rotate it.
5. **Why "Jarvis, start a new session" fails.** Creating/resetting a session is an
   *operator gateway RPC* (`sessions.create` / `sessions.reset`, requires
   `operator.write`/`admin`), **not an agent tool**. The agent has no way to call it —
   it can only spawn a *subagent* (a delegation tool it does have). Session lifecycle
   belongs to the client (UACR), by OpenClaw's design.

### Storage map + reboot survival

```
   You ── hold Numpad-0 ──▶  UACR daemon (uacr.service)
                              │
                              │  sessionKey = "uacr:uacr_ab12cd34ef56"   (pinned, reused)
                              │
              ┌───────────────┴────────────────────────────────────────────┐
              │                                                             │
     UACR SIDE (pointer + log)                          OPENCLAW SIDE (real history)
     ~/uacr/state/uacr.db  (SQLite)           ws://127.0.0.1:18789  →  gateway
       • sessions: openclaw → uacr:uacr_ab12cd34ef56      │
       • turns:    every user_text + final_text           │  resolves via index:
                                                          ▼
                                        ~/.openclaw/agents/main/sessions/sessions.json
                                          key "agent:main:uacr:uacr_ab12cd34ef56"
                                                          │  → sessionId <uuid>-…
                                                          ▼
                                        ~/.openclaw/agents/main/sessions/<uuid>-….jsonl
                                          • 1 line per message/event  (the conversation)
                                          • <uuid>-….checkpoint.*.jsonl  (compaction)

   ─────────────────────────────  REBOOT  ─────────────────────────────
   Linger=yes + both services `enabled` ⇒ uacr.service AND openclaw-gateway.service
   auto-start. UACR reads the SAME sessionKey from uacr.db; OpenClaw resolves it to the
   SAME .jsonl. ⇒ You press the hotkey and continue the exact same conversation, full
   context intact. Nothing is lost on reboot.
```

**In short:** one durable conversation, mirrored as a UACR pointer (`state/uacr.db`) and
the authoritative OpenClaw transcript (`…/sessions/<uuid>-….jsonl`). It survives reboot
on both sides. It only ever becomes a *new* session if UACR is told to rotate the key —
which today it never does (see the roadmap note on a voice "new session" command).
