"""Public API that agent adapters import.

An adapter lives in ``adapters/<id>/adapter.py`` next to a ``manifest.yaml``
and must expose a module-level class named ``Adapter`` implementing
:class:`AgentAdapter`. See docs/03-agent-adapter-spec.md (normative).
"""

from __future__ import annotations

import abc
import os
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, Optional

from uacr.events import make_event  # noqa: F401  (re-exported for adapters)


class AdapterInitError(Exception):
    """Raised by initialize() when the agent is unreachable.

    ``remedy`` is a human-actionable sentence the runtime will log and
    (optionally) speak, e.g. how to enable the agent's API.
    """

    def __init__(self, message: str, remedy: str = ""):
        super().__init__(message)
        self.remedy = remedy


@dataclass
class AdapterConfig:
    """Everything an adapter gets at initialize() time."""

    id: str
    manifest: Dict[str, Any]
    settings: Dict[str, Any]  # the agents.<id> block from uacr.yaml
    data_dir: str  # writable scratch dir private to this adapter

    def secret(self, env_name: str) -> Optional[str]:
        """Read a secret by env-var name (loaded from config/uacr.env)."""
        return os.environ.get(env_name)


@dataclass
class SessionRef:
    """Opaque agent-side session reference, persisted by the runtime."""

    agent_id: str
    key: str  # adapter-defined (Hermes session_id, OpenClaw sessionKey, ...)


@dataclass
class TurnMeta:
    uacr_session: str
    turn_id: str
    source: str = "voice"  # voice | simulate | api
    # Per-turn system-prompt overlay the runtime asks the agent to honor for
    # THIS turn only (e.g. "you're speaking aloud, be conversational"). The
    # agent's persistent personality (its SOUL/system files) is untouched.
    # Adapters map this to their native field: OpenClaw -> extraSystemPrompt,
    # Hermes -> instructions. None = no overlay.
    system_hint: Optional[str] = None


@dataclass
class TurnHandle:
    """Returned by send_message(); identifies one in-flight agent turn."""

    agent_id: str
    turn_id: str
    native_id: str  # run_id (Hermes) / runId (OpenClaw) / adapter-defined
    session: SessionRef
    extra: Dict[str, Any] = field(default_factory=dict)


@dataclass
class AdapterStatus:
    state: str  # ok | degraded | unavailable
    detail: str = ""
    latency_ms: float = 0.0


# Adapters publish through this: an async callable taking a UACREvent dict.
EventPublisher = Callable[[Dict[str, Any]], Awaitable[None]]


class AgentAdapter(abc.ABC):
    """Contract every adapter implements (rules A1–A5 in the spec)."""

    @abc.abstractmethod
    async def initialize(self, config: AdapterConfig, publish: EventPublisher) -> None: ...

    @abc.abstractmethod
    async def shutdown(self) -> None: ...

    @abc.abstractmethod
    async def start_session(self, hint: Optional[str] = None) -> SessionRef: ...

    @abc.abstractmethod
    async def send_message(
        self, session: SessionRef, text: str, meta: TurnMeta
    ) -> TurnHandle: ...

    @abc.abstractmethod
    def stream_response(self, handle: TurnHandle) -> AsyncIterator[Dict[str, Any]]: ...

    @abc.abstractmethod
    async def interrupt(self, handle: TurnHandle, reason: str = "") -> bool: ...

    async def resolve_approval(
        self, approval_id: str, decision: bool, note: str = ""
    ) -> None:
        """Default: no approval support. Override when manifest declares it."""
        raise NotImplementedError(f"{type(self).__name__} does not support approvals")

    @abc.abstractmethod
    async def get_status(self) -> AdapterStatus: ...
