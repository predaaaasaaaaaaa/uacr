# Risk Analysis

Ordered by (likelihood × impact). Every mitigation is grounded in discovered facts.

## R1 — Memory pressure (HIGH / HIGH)
7.1 GiB total RAM; at rest ~3.4 GiB free with openclaw-gateway alone at ~780 MB.
Adding torch-based audio would sink the machine.
**Mitigation:** faster-whisper (CTranslate2, no torch) `base` int8 ≈ 150 MB; hard
budget < 400 MB RSS for uacrd; memory watchdog logs RSS to the bus; never load the
qwen3:8b router by default. **Trigger to revisit:** RSS > 500 MB or swap activity.

## R2 — Wayland migration breaks hotkeys (MEDIUM / HIGH)
Global capture relies on the session being X11 (verified today). Ubuntu 24.04 defaults
to Wayland; a session switch (upgrade, user toggle at login) silently kills pynput.
**Mitigation:** startup probe asserts `XDG_SESSION_TYPE=x11` and speaks/logs a clear
error otherwise; documented fallback = evdev backend (requires the user adding
the user to the `input` group — one command, user-approved); design keeps the hotkey
subsystem swappable behind a 3-method interface (`start/stop/on_key`).

## R3 — Hermes api_server never enabled (MEDIUM / HIGH for phase 2)
The integration point exists but is off (`api_server: disconnected` in gateway state);
enabling requires the user to edit `~/.hermes/.env` (UACR must not).
**Mitigation:** Phase 0 checklist front-loads it; `initialize()` returns the exact
remedy string; Hermes adapter degrades gracefully while OpenClaw remains usable.

## R4 — GPU/VRAM contention (MEDIUM / MEDIUM)
RTX 2050 4 GB already hosts llama-embed (757 MiB); ollama loads models on demand.
CUDA whisper could OOM or evict the embedder that GBrain/OpenClaw memory relies on.
**Mitigation:** CPU-only STT by default (12 threads are sufficient for `base`);
`stt.device: cuda` documented as opt-in with the contention warning.

## R5 — edge-tts is a network/ToS dependency (MEDIUM / MEDIUM)
Primary TTS calls Microsoft's endpoint; offline = silent assistant; service could change.
**Mitigation:** piper installed locally from day one with automatic failover (pattern
copied from Hermes' provider fallback design); failover event on bus; earcons still work.

## R6 — Muted/misconfigured audio devices (HIGH / LOW)
Sink is *currently muted at volume 0* — TTS would appear broken on first run. Laptop
mic gain, device index drift after docking, etc.
**Mitigation:** Phase 0 checklist; startup audio self-test (play earcon, read mic RMS
for 200 ms) publishing `voice.selftest` results to bus + `/health`.

## R7 — OpenClaw protocol drift (MEDIUM / MEDIUM)
Method catalog was extracted from minified `dist/` of 2026.4.15; OpenClaw updates
monthly and the WS schema is internal. `openclaw update` could rename methods.
**Mitigation:** adapter pins to the smallest method set (`connect`, `agent`/`chat.send`,
`chat.abort`, `sessions.messages.subscribe`, `health`, `exec.approval.*`); conformance
suite re-run after any OpenClaw update; CLI fallback (`openclaw gateway call`,
`openclaw agent --json`) as a second transport that survives frame-level changes.

## R8 — Gateway token security (LOW / HIGH)
UACR reads the OpenClaw operator token (full scopes today) and will hold a Hermes API
key. Loopback-only binds limit exposure, but any local process could hit 7477 too.
**Mitigation:** secrets in `config/uacr.env` (0600); bus is loopback + read-only in v1;
`POST /say`/`/simulate` gated to loopback origin (token auth in v2); recommend a
device-scoped OpenClaw token (`openclaw devices`) instead of the admin token when the
user is ready; never log secrets (redaction in event sink).

## R9 — Voice loop feedback / echo (MEDIUM / LOW)
Laptop mic + speakers: TTS playback can leak into the next PTT capture; agents could
"hear themselves".
**Mitigation:** PTT (not open mic) is the phase-1 activation model; TTS pauses on PTT
press (barge-in) so capture never overlaps playback; VAD/echo-cancel
(PipeWire `filter-chain` is already running and supports AEC) noted for phase 8.

## R10 — Whisper hallucination on silence/noise (MEDIUM / LOW)
Whisper emits plausible text for empty audio; a phantom "stop" could interrupt a run.
**Mitigation:** RMS gate before STT (Hermes uses `silence_threshold: 200` — same idea);
`no_speech_prob` threshold; interrupt phrases require confidence + active-run context.

## R11 — Two agents, one machine, shared side effects (LOW / MEDIUM)
OpenClaw runs with `exec.security: full`; both agents share MiniMax quota; concurrent
voice-dispatched tasks could collide on files/ports.
**Mitigation:** UACR serializes voice turns per agent by default; approvals are always
voiced; the bus gives one audit trail across both agents (that's half the point of UACR).

## R12 — Scope creep into agent territory (MEDIUM / MEDIUM)
The Jarvis vision tempts UACR to grow tools, memory, and reasoning.
**Mitigation:** the "What UACR does NOT do" contract in `02-architecture.md`; anything
requiring reasoning is routed to an agent; UACR's only intelligence is routing policy.

## Dependency watchlist

| Dependency | Version today | Watch for |
|---|---|---|
| hermes-agent | 0.17.0 | api_server endpoint/scheme changes on update |
| OpenClaw | 2026.4.15 | gateway method renames, token scheme, port defaults |
| PipeWire | 1.0.5 | device naming changes affecting `input_device: default` |
| pynput/X11 | session=x11 | Wayland switch (R2) |
| edge-tts | 7.2.7 | endpoint/ToS changes (R5) |
| faster-whisper | 1.2.1 | CTranslate2 ABI vs CPU (AVX) — pin wheels |
