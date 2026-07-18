"""UACR — Universal Agent Communication Runtime.

A voice-first interaction and orchestration layer for local AI agents.
UACR is not an agent: it owns push-to-talk capture, STT, TTS, routing,
and a normalized event bus. Agents (Hermes, OpenClaw, ...) are reached
through adapters and are never modified.
"""

__version__ = "0.1.0"
