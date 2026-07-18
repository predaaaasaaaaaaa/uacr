"""Configuration loading for UACR.

One YAML file (config/uacr.yaml) deep-merged over built-in defaults, plus an
optional config/uacr.env file (KEY=VALUE lines) loaded into os.environ for
secrets — mirroring the systemd EnvironmentFile= behavior for foreground runs.
"""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any, Dict

import yaml

UACR_HOME = Path(os.environ.get("UACR_HOME", Path(__file__).resolve().parents[2]))

DEFAULTS: Dict[str, Any] = {
    "hotkey": {
        "key": "KP_0",
        "mode": "hold",  # hold | toggle
        "double_tap_cancel": True,
    },
    "audio": {
        "input_device": None,  # None = PipeWire/PortAudio default source
        "sample_rate": 16000,
        "channels": 1,
        "earcons": True,
        "max_recording_seconds": 120,
        "min_rms": 0.003,  # silence gate: discard captures quieter than this
    },
    "stt": {
        "engine": "faster-whisper",
        "model": "base",
        "device": "cpu",
        "compute_type": "int8",
        "language": "en",  # "" = autodetect
    },
    "tts": {
        "engine": "edge",  # edge | piper
        "edge_voice": "en-GB-RyanNeural",  # British male — JARVIS timbre
        "piper_voice": "",  # path to a piper .onnx voice; empty = no fallback
        "rate": "+0%",
    },
    "persona": {
        # Per-turn voice-mode overlay injected as extraSystemPrompt/instructions.
        # Empty voice_mode_prompt or enabled:false = no overlay (agent unchanged).
        "enabled": True,
        "voice_mode_prompt": (
            "You are being spoken aloud through a real-time voice interface, "
            "like JARVIS from Iron Man. The user is listening, not reading. "
            "Reply in warm, natural, conversational spoken English — full "
            "sentences, not notes. Lead with the answer or the action taken. "
            "Never output markdown, code blocks, lists, URLs, emoji, or file "
            "paths; describe them in words instead. Keep it to 1-4 sentences "
            "unless asked for detail. Be witty and dry when it fits, never "
            "robotic, never a wall of text."
        ),
    },
    "narration": {
        "policy": "digest",  # digest | verbose | silent
        "quiet_seconds": 20,
        "speak_deltas": False,
        "max_spoken_chars": 900,  # long answers are truncated for voice
    },
    "router": {
        "default_agent": "openclaw",
        "switch_phrases": {
            "hermes": ["talk to hermes", "ask hermes", "hey hermes"],
            "openclaw": ["talk to openclaw", "ask openclaw", "ask claw", "hey claw"],
        },
        "interrupt_phrases": ["stop", "stop it", "cancel", "cancel that", "abort"],
        "approve_phrases": ["approve", "approved", "yes do it", "go ahead", "allow"],
        "deny_phrases": ["deny", "denied", "no", "don't", "do not"],
    },
    "bus": {
        "host": "127.0.0.1",
        "port": 7477,
        "ring_buffer": 500,
    },
    "agents": {
        "hermes": {
            "enabled": True,
            "base_url": "http://127.0.0.1:8642",
            "api_key_env": "HERMES_API_SERVER_KEY",
        },
        "openclaw": {
            "enabled": True,
            "url": "ws://127.0.0.1:18789",
            "token_env": "OPENCLAW_GATEWAY_TOKEN",
            "token_source": "openclaw-config",  # fallback: read ~/.openclaw/openclaw.json
        },
    },
    "logging": {"level": "INFO"},
}


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_env_file(path: Path) -> None:
    """Load KEY=VALUE lines into os.environ (existing env wins)."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def load_config(path: str | os.PathLike | None = None) -> Dict[str, Any]:
    cfg_path = Path(path) if path else UACR_HOME / "config" / "uacr.yaml"
    user_cfg: Dict[str, Any] = {}
    if cfg_path.exists():
        user_cfg = yaml.safe_load(cfg_path.read_text()) or {}
    load_env_file(UACR_HOME / "config" / "uacr.env")
    cfg = _deep_merge(DEFAULTS, user_cfg)
    cfg["_home"] = str(UACR_HOME)
    return cfg
