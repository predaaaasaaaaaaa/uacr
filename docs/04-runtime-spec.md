# Runtime Specification — `uacrd`

## Process model

One daemon, one asyncio event loop, five supervised subsystems. Each subsystem is a
task group with independent restart; a subsystem crash never kills the daemon.

```
uacrd
├── hotkey     — X11 global key listener (pynput) in a thread → loop-safe queue
├── voice      — capture (sounddevice), STT worker (faster-whisper), TTS player
├── bus        — in-proc pub/sub + WS/HTTP server on 127.0.0.1:7477 + JSONL sink
├── router     — transcript → (agent, session, intent) resolution
└── adapters   — adapter host: load, supervise, health-probe adapters/<id>/
```

## Filesystem layout (everything under `~/uacr/`)

```
uacr/
├── README.md                  # this package's front door
├── docs/                      # architecture package (this folder)
├── config/
│   └── uacr.yaml              # single config file (schema below)
├── adapters/
│   ├── hermes/                # reference adapter (manifest.yaml + adapter.py)
│   └── openclaw/              # reference adapter
├── src/uacr/                  # implementation (phase 1+; not yet written)
├── state/
│   └── uacr.db                # SQLite: sessions, turns, transcripts, settings
├── logs/
│   ├── uacrd.log              # rotating daemon log
│   └── events-YYYYMMDD.jsonl  # full event stream (lossless observability)
├── venv/                      # private virtualenv (python3.12 -m venv)
└── systemd/
    └── uacr.service           # template for ~/.config/systemd/user/uacr.service
```

## Configuration schema (`config/uacr.yaml`)

```yaml
schema: uacr/config/v1
hotkey:
  key: KP_0                # X11 keysym; any pynput-expressible key
  mode: hold               # hold (PTT) | toggle
  double_tap_cancel: true  # double-tap = stop TTS + interrupt active turn
audio:
  input_device: default    # PipeWire default source (ALC256 mic)
  sample_rate: 16000
  channels: 1
  earcons: true            # start/stop beeps
stt:
  engine: faster-whisper
  model: base              # base|small|… (int8)
  device: cpu              # cpu | cuda (VRAM contended — see risk analysis)
  language: en             # '' = autodetect
tts:
  engine: edge             # edge | piper
  edge_voice: en-US-AriaNeural
  piper_voice: en_US-lessac-medium   # local fallback, auto-used when offline
  sentence_streaming: true
narration:
  policy: digest           # digest | verbose | silent
  quiet_seconds: 20        # min silence before a tool.* event is voiced
router:
  default_agent: hermes
  switch_phrases:
    hermes:   ["talk to hermes", "ask hermes"]
    openclaw: ["talk to openclaw", "ask openclaw", "ask claw"]
  interrupt_phrases: ["stop", "cancel that", "abort"]
  llm_intent: off          # opt-in: ollama qwen3:8b on 127.0.0.1:11434
bus:
  listen: 127.0.0.1:7477
  ring_buffer: 500
agents:
  hermes:
    enabled: true
    base_url: http://127.0.0.1:8642
    api_key_env: HERMES_API_SERVER_KEY   # value lives in config/uacr.env (0600)
  openclaw:
    enabled: true
    url: ws://127.0.0.1:18789
    token_source: openclaw-config        # reads ~/.openclaw/openclaw.json (read-only)
```

Secrets live in `config/uacr.env` (chmod 0600), loaded by the systemd unit via
`EnvironmentFile=`. UACR never persists other systems' tokens into its own state.

## State machine (voice front-end)

```
IDLE ──press──▶ RECORDING ──release──▶ TRANSCRIBING ──▶ DISPATCHED ──▶ AGENT_RUNNING
 ▲                  │ (>120s cap)                                        │
 │                  ▼                                                    ▼
 └── cancel ── (discard)                    SPEAKING ◀── final text ── events
        ▲                                       │
        └── press (barge-in: pause TTS) ────────┘
```

Rules:
- Press during `SPEAKING` → pause playback instantly (<100 ms), enter `RECORDING`
- Press during `AGENT_RUNNING` → new turn is queued to the **same** session
  (steering); phrase-matched interrupts call `Adapter.interrupt()` instead
- Recording hard cap 120 s (mirrors Hermes `max_recording_seconds`)
- Empty/no-speech transcript → soft earcon, back to `IDLE`, nothing dispatched

## Bus server (`127.0.0.1:7477`)

- `GET /health` → `{ok, uptime_s, adapters: {hermes: ok, openclaw: ok}, voice: {...}}`
- `GET /ws` → WebSocket; on connect the server replays the ring buffer (last 500
  events) then streams live. Read-only in v1 (observers, dashboards, TUI).
- `POST /say {text}` → speak text via TTS (lets agents/scripts narrate proactively —
  authenticated by loopback origin in v1, token in v2)
- `POST /simulate {text}` → inject a turn as if spoken (testing without a mic)

## systemd unit (template — installed by the user, not by discovery)

```ini
[Unit]
Description=UACR — Universal Agent Communication Runtime
After=network-online.target pipewire.service

[Service]
Type=simple
ExecStart=~/uacr/venv/bin/python -m uacr.daemon
WorkingDirectory=~/uacr
EnvironmentFile=~/uacr/config/uacr.env
Environment=DISPLAY=:1
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
```

Note: the hotkey listener needs `DISPLAY`/X auth; running as a user unit in the
graphical session (as both existing gateways already do) provides it. `Linger=yes`
is already set for the user.

## Latency budget (targets, phase 1)

| Segment | Target | Basis |
|---|---|---|
| key release → transcript.final | < 1.5 s for ≤10 s utterance | faster-whisper base int8, 12 threads |
| transcript → adapter dispatch | < 50 ms | keyword router |
| dispatch → first agent event | agent-bound (MiniMax cloud ≈ 1–3 s) | outside UACR control |
| final text → first audio | < 700 ms | edge-tts streaming; piper ≈ similar CPU |
| barge-in (press → TTS silent) | < 100 ms | sounddevice stream abort |

## Failure behavior

- Adapter down → spoken once: "Hermes is unreachable — {remedy}"; router falls back
  to the other enabled agent only if the user asks
- STT model load failure → daemon stays up, `/health` degraded, hotkey beeps error
- edge-tts network failure → automatic piper fallback, `agent.progress` note on bus
- Daemon crash → systemd restarts in 5 s; sessions resume from SQLite; adapters
  re-attach to their agents' native sessions (both agents own their histories)
