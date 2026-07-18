# Environment Assessment — Ubuntu Host

> Snapshot taken 2026-07-06 by direct inspection. This machine is the specification.

## Platform

| Fact | Value |
|---|---|
| OS | Ubuntu 24.04.4 LTS, kernel 6.17.0-35-generic |
| Session | **X11** (`XDG_SESSION_TYPE=x11`), GNOME (`ubuntu:GNOME`), `DISPLAY=:1`, seat0/tty2 |
| CPU | 12 hardware threads |
| RAM | **7.1 GiB total** — ~3.4 GiB available at rest (tight!) |
| GPU | NVIDIA GeForce RTX 2050, **4 GiB VRAM** (~757 MiB in use at rest by llama-embed) |
| User | regular desktop user (sudo-capable) — **not in `input` group** |
| Linger | `Linger=yes` → systemd user services run without an active login session |

## Audio stack

- **PipeWire 1.0.5** (`/usr/bin/pipewire`, PID 2102) + WirePlumber 1.0.5 session manager
- **pipewire-pulse** (PID 2108) provides the PulseAudio compatibility API
  (`pactl` binary itself is *not* installed; `wpctl` is)
- A second pipewire instance runs `filter-chain.conf` (`filter-chain.service`)
- ALSA layer present: `arecord`/`aplay` 1.2.9
- Devices:
  - **Capture**: card 1 `HD-Audio Generic / ALC256 Analog` — internal laptop mic,
    PipeWire source #53 `Family 17h/19h HD Audio Controller Analog Stereo` (vol 1.00)
  - **Playback**: sink #52 same controller — **currently vol 0.00 MUTED** (first-run
    checklist item: unmute before TTS testing)
  - Webcam `USB2.0 HD UVC WebCam` (v4l2) — future A/V input option
- `ffmpeg 6.1.1` installed (transcode Opus/MP3/WAV — same dependency Hermes TTS uses)
- PortAudio consumers proven on this machine: Hermes venv has working `sounddevice 0.5.5`

## Input devices & keyboard event options

- `/dev/input/event*` are `root:input 660`; user lacks `input` group →
  **raw evdev is unavailable without a config change** (which discovery rules forbid making now)
- `/dev/uinput` exists (root-only) — irrelevant for capture, relevant only for synthetic input
- **X11 session is the decisive fact**: global key capture (grab/XRecord) works from any
  user process via Xlib — `pynput` can observe keys globally, including **KP_0 (numpad 0)**
  press *and release* (needed for push-to-talk hold semantics), with no elevated privileges
- No `ydotool`, `evtest`, or `xdotool` installed
- GNOME custom shortcuts (gsettings/media-keys) exist but only fire on *press*, no
  *release* event → unsuitable for hold-to-talk; not chosen
- Risk noted: Ubuntu 24.04 defaults to Wayland; this machine currently runs X11. If the
  session ever switches to Wayland, pynput global capture breaks → migration path is
  evdev (add user to `input` group, one-line change, user-approved) — see risk analysis

## Service management & IPC

- **systemd user units** are the established pattern on this machine:
  `hermes-gateway.service`, `openclaw-gateway.service` (both enabled, `Restart=always`,
  `WantedBy=default.target`) — UACR will follow the identical pattern
- System units: `ollama.service`, `llama-embed.service`
- D-Bus session bus active (`dbus.service`); `notify-send`/desktop notifications available
- IPC mechanisms in active local use: loopback TCP (HTTP/WS/SSE), SQLite files, JSON
  state files, Unix signals (Hermes reload = SIGUSR1)

## Local networking (loopback service map)

| Port | Service | Notes |
|---|---|---|
| 8081 | `llama-server` (llama.cpp) | `--embeddings`, bge-m3 blob, GPU offload, systemd `llama-embed.service` |
| 11434 | Ollama 0.20.2 (binds `*`) | models: `bge-m3:latest` (1.2 GB), **`qwen3:8b-q8_0` (8.9 GB)** |
| 18789 | OpenClaw WS gateway + Control UI | loopback, token auth |
| 18791 | OpenClaw browser control | loopback, 401 without auth |
| 8642 | (reserved) Hermes api_server | default port when enabled; currently **off** |
| 22, 631, 53 | sshd, CUPS, resolved | standard |
| 100.89.53.94 | Tailscale (1.98.3) | tailnet reachability for future remote access |

## AI/ML tooling present

- **Hermes venv**: `faster-whisper 1.2.1` (CTranslate2 — the right local STT engine),
  `sounddevice`, `edge-tts 7.2.7`, `openai-whisper`
- **System python 3.12.3** site: `openai-whisper 20250625`, `torch 2.8.0`, `numpy 2.4.4`;
  `whisper` CLI at `~/.local/bin/whisper` (heavyweight; not preferred for real-time)
- Node.js v22.22.2; bun present (`~/.bun`); npm global prefix `~/.npm-global`
- **GBrain** knowledge layer: `~/.gbrain/brain.pglite` (PGLite, 65 MB, ~160 pages),
  CLI `~/.bun/bin/gbrain`, embedder = llama-server bge-m3 on :8081; Hermes
  already has a `gbrain-query` skill — optional context source for UACR later
- Other projects observed (not dependencies): `nexora/`, `mind-agent/`, `self-improving/`,
  `gemma-env/`, `llama.cpp-master/`, `hermes-demo/`

## Resource budget conclusion

At rest the machine already runs: openclaw-gateway (~780 MB), hermes gateway (~38 MB),
ollama + llama-embed (GPU 757 MiB), GNOME. With ~3.4 GiB RAM headroom:

- UACR daemon target: **< 400 MB RSS** including a loaded faster-whisper model
- STT: faster-whisper **`base` int8 on CPU** (~150 MB, realtime on 12 threads);
  `small` int8 optional upgrade; GPU decode possible but VRAM is contended — CPU first
- TTS: edge-tts is network-based (no local footprint); **piper** as the local fallback
- Do **not** run qwen3:8b routing by default (8.9 GB model on 4 GB VRAM/7 GB RAM =
  heavy swap risk); keyword routing first, LLM routing opt-in
