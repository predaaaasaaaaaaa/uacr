# Recommended Technology Choices

Every choice is justified by a fact discovered on this machine (→ see discovery docs).

| Concern | Choice | Justification (discovered) | Rejected alternatives |
|---|---|---|---|
| Language/runtime | **Python 3.12 + asyncio**, private venv in `uacr/venv` | Python 3.12.3 on host; the entire proven voice stack on this machine is Python (Hermes venv); asyncio matches the SSE/WS adapter model | Node 22 (viable, but voice libs — PortAudio/CTranslate2 — are mature in Python here); Rust (no ecosystem present on machine, slower iteration) |
| Global hotkey | **pynput (X11)** | Session is X11 (`XDG_SESSION_TYPE=x11`, DISPLAY=:1); needs no privileges; delivers press **and** release for KP_0 | `evdev` (user not in `input` group — config change forbidden in this phase; documented as Wayland migration path); `keyboard` lib (needs root); GNOME custom shortcuts (no key-release events → can't do hold-to-talk) |
| Audio capture | **sounddevice (PortAudio) → PipeWire** | sounddevice 0.5.5 already proven in Hermes venv against this exact PipeWire 1.0.5 stack; mic = ALC256 analog source #53 | raw ALSA `arecord` subprocess (no streaming control); GStreamer (heavier, nothing on machine uses it) |
| STT | **faster-whisper, `base` int8, CPU** (config-upgradable to `small`/CUDA) | v1.2.1 proven in Hermes venv; Hermes config already runs `stt.provider: local, model: base`; 12 CPU threads; RTX 2050 4 GB is contended by llama-embed (757 MiB resident) | openai-whisper+torch (installed system-wide but heavyweight, ~2 GB RAM torch import); cloud STT (violates local-first); vosk (not installed, lower accuracy) |
| TTS | **edge-tts primary, piper fallback** | Identical to Hermes' shipped default/fallback pair (`tts.provider: edge`, `tts.piper.voice` preconfigured); edge-tts 7.2.7 proven on machine; ffmpeg 6.1.1 present for transcode | ElevenLabs/OpenAI TTS (API keys + cost); NeuTTS/KittenTTS (heavier local models on 7 GiB RAM); espeak (robotic, poor UX for a Jarvis-style system) |
| Hermes transport | **HTTP + SSE to api_server (127.0.0.1:8642)** | Complete runs API with SSE lifecycle events, stop, approvals already implemented inside the running gateway; one env-var to enable | Relay connector WS (marked EXPERIMENTAL in source, schema unstable); driving `hermes` CLI (no structured events); Telegram loop-through (adds cloud RTT + noise) |
| OpenClaw transport | **WebSocket RPC (ws://127.0.0.1:18789)** with `openclaw gateway call` CLI as fallback | Live token-authed gateway; method catalog extracted from `method-scopes` (agent, chat.send/abort, sessions.messages.subscribe, exec.approval.*) | node-role pairing (deeper, admin-heavier; phase 7 candidate); `openclaw agent` CLI-only (no streaming) |
| Event bus | **in-proc asyncio pub/sub + WS mirror on 127.0.0.1:7477 + JSONL log** | Loopback TCP/WS is the machine's established IPC (18789, 8081, 11434…); JSONL mirrors OpenClaw's `--raw-stream` pattern | Redis/NATS/MQTT (new infra on a 7 GiB box for a single-process need); D-Bus (poor streaming ergonomics, session-scoped) |
| State | **SQLite (WAL)** in `state/uacr.db` | Both agents persist with SQLite on this machine (`state.db`, `kanban.db`) | Postgres (overkill); JSON files (no concurrent-safe history) |
| Service mgmt | **systemd user unit + Restart=always** | Exact pattern of `hermes-gateway.service` and `openclaw-gateway.service`; `Linger=yes` already enabled for the user | system unit (needs root, loses DISPLAY/X auth); autostart .desktop (no restart supervision) |
| Routing | **Keyword/phrase rules; opt-in LLM intent via Ollama qwen3:8b (127.0.0.1:11434)** | Ollama 0.20.2 with qwen3:8b-q8_0 present — but 8.9 GB model vs 7.1 GiB RAM ⇒ unsafe as default | always-on LLM router (RAM); embedding router via bge-m3 (:8081) — viable later, adds moving part now |
| Notifications (visual) | **D-Bus desktop notifications** (`notify-send`) | D-Bus session bus active; GNOME present | custom overlay UI (phase 6+ dashboard instead) |
| Remote access (future) | **Tailscale** (present, 1.98.3, IP 100.89.53.94) | Already installed and up; OpenClaw ships tailscale modes as precedent | opening LAN ports (worse security posture) |

## Python dependency set (phase 1, to be installed in `uacr/venv` only)

```
faster-whisper==1.2.*      # STT (CTranslate2)
sounddevice==0.5.*         # capture/playback (PortAudio → PipeWire)
numpy                      # audio buffers
pynput                     # X11 global hotkey
edge-tts==7.*              # primary TTS
piper-tts                  # local TTS fallback (+ 1 voice model download)
aiohttp                    # bus HTTP/WS server + Hermes SSE client
websockets                 # OpenClaw gateway client
pyyaml, pydantic           # config + event schemas
python-ulid                # event ids
```

Versions pinned at implementation time against what's proven in the Hermes venv
(faster-whisper 1.2.1, sounddevice 0.5.5, edge-tts 7.2.7, websockets 15.x, aiohttp 3.13.x).
