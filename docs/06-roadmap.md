# Development Roadmap

Maps 1:1 to the phase gates in `the build spec`. Each phase has an exit
criterion that is demonstrable on this machine.

## Phase 0 — Prerequisites (user-performed, 15 min)

UACR discovery/architecture rules forbid modifying other systems; these are the only
manual steps, all outside UACR:

- [ ] **Enable Hermes api_server**: add to `~/.hermes/.env`:
      `API_SERVER_ENABLED=true` and `API_SERVER_KEY=<generate a long random key>`;
      then `systemctl --user restart hermes-gateway.service`;
      verify `curl -H "Authorization: Bearer $KEY" http://127.0.0.1:8642/health`
- [ ] **Unmute the output sink** (currently `vol 0.00 MUTED`):
      `wpctl set-mute @DEFAULT_AUDIO_SINK@ 0 && wpctl set-volume @DEFAULT_AUDIO_SINK@ 0.8`
- [ ] Confirm mic works: `arecord -d 3 -f S16_LE -r 16000 /tmp/mic.wav && aplay /tmp/mic.wav`
- [ ] Copy the OpenClaw gateway token into `uacr/config/uacr.env`
      (from `~/.openclaw/openclaw.json` → `gateway.auth.token`) — or grant a scoped
      token via `openclaw devices` later

## Phase 1 — Push-to-talk communication layer  *(exit: talk to the machine)*

Build `uacrd` skeleton: hotkey (KP_0 hold) → capture → faster-whisper → transcript
event → TTS echo ("You said: …"). Event bus + JSONL log + `/health` live.
- Exit test: hold KP_0, speak, release → machine speaks the transcript back < 3 s;
  `wscat -c ws://127.0.0.1:7477/ws` shows the full event trail.

## Phase 2 — Hermes integration  *(exit: voice-drive Hermes)*

Implement `adapters/hermes/` per the adapter spec (HTTP + SSE runs API). Narration
governor (digest policy). Interrupt phrases → `/v1/runs/{id}/stop`. Approval requests
voiced + resolvable by voice.
- Exit test: "ask hermes what's in my home directory" → spoken progress + spoken answer;
  "stop" aborts a long run; conformance checklist §4 all green.

## Phase 3 — OpenClaw integration  *(exit: voice-drive OpenClaw)*

Implement `adapters/openclaw/` (WS `connect` handshake, `agent`/`chat.send`,
`sessions.messages.subscribe` streaming, `chat.abort`, `exec.approval.*` voiced).
- Exit test: same conformance battery against OpenClaw; exec approval spoken and
  approved by voice.

## Phase 4 — Unified routing  *(exit: one key, many agents)*

Router with default agent, switch phrases, per-agent session continuity, steering
(new turn while agent runs). `POST /simulate` for scripted regression tests.
- Exit test: alternate "ask hermes…", "ask claw…" in one conversation; sessions stay
  separate; transcripts recorded in SQLite.

## Phase 5 — Real-time narration & progress  *(exit: it feels alive)*

Tune narration policy (quiet-period tool digests, sentence-streamed TTS of deltas,
earcons). Barge-in polish (<100 ms). Desktop notifications for non-voiced detail.
- Exit test: kick a multi-minute agent task and receive periodic spoken updates that
  never overlap or spam; barge-in mid-sentence works.

## Phase 6 — Persistent operating runtime  *(exit: survives everything)*

`uacr.service` user unit installed + enabled; crash-restart drills; log rotation;
health self-monitoring; simple TUI/dashboard consuming the bus WS.
- Exit test: `systemctl --user kill uacr` mid-turn → back in ≤5 s, resumes narrating an
  in-flight Hermes run (agents own the run; UACR re-attaches to the SSE feed);
  reboot → everything returns via linger.

## Phase 7 — Multi-agent coordination

Fan-out turns ("ask both…"), agent-to-agent handoffs brokered on the bus,
`POST /say` for proactive agent narration, optional OpenClaw node-role pairing,
optional LLM intent router (qwen3:8b) and GBrain context enrichment.

## Phase 8 — Jarvis-style OS layer

Wake-word (OpenClaw `voicewake.*` precedent / openWakeWord), continuous VAD mode
(mirroring Hermes `start_continuous`), Tailscale remote voice client, camera input
(UVC webcam present), richer dashboard, multi-user profiles.

## Non-goals at every phase

Reimplementing agent tools; modifying `~/.hermes` or `~/.openclaw`;
cloud dependencies in the core loop; running as root.
