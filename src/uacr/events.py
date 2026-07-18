"""UACREvent — the single normalized event envelope used everywhere.

Schema: uacr/event/v1 (see docs/03-agent-adapter-spec.md §3).
"""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional


def make_event(
    source: str,
    etype: str,
    data: Optional[Dict[str, Any]] = None,
    *,
    session: Optional[str] = None,
    turn: Optional[str] = None,
    raw: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    evt: Dict[str, Any] = {
        "v": 1,
        "id": f"evt_{uuid.uuid4().hex[:20]}",
        "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "mono": time.monotonic(),
        "source": source,
        "type": etype,
        "data": data or {},
    }
    if session:
        evt["session"] = session
    if turn:
        evt["turn"] = turn
    if raw is not None:
        evt["raw"] = raw
    return evt


# Terminal event types for an agent turn.
TERMINAL_EVENTS = frozenset(
    {"agent.run.completed", "agent.run.failed", "agent.run.cancelled"}
)
