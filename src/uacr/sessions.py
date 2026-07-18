"""SQLite persistence: session mappings and turn transcripts."""

from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    agent_id      TEXT NOT NULL,
    uacr_session  TEXT NOT NULL,
    agent_session TEXT NOT NULL,
    created_at    REAL NOT NULL,
    PRIMARY KEY (agent_id, uacr_session)
);
CREATE TABLE IF NOT EXISTS turns (
    turn_id    TEXT PRIMARY KEY,
    ts         REAL NOT NULL,
    agent_id   TEXT NOT NULL,
    uacr_session TEXT NOT NULL,
    user_text  TEXT NOT NULL,
    final_text TEXT,
    status     TEXT NOT NULL DEFAULT 'running'
);
"""


class SessionStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(_SCHEMA)
        self._lock = threading.Lock()

    def get_or_create(self, agent_id: str, agent_session_factory) -> tuple[str, str]:
        """Return (uacr_session, agent_session) for the agent's active session."""
        with self._lock:
            row = self._db.execute(
                "SELECT uacr_session, agent_session FROM sessions "
                "WHERE agent_id=? ORDER BY created_at DESC LIMIT 1",
                (agent_id,),
            ).fetchone()
            if row:
                return row[0], row[1]
            uacr_session = f"uacr_{uuid.uuid4().hex[:12]}"
            agent_session = agent_session_factory(uacr_session)
            self._db.execute(
                "INSERT INTO sessions VALUES (?,?,?,?)",
                (agent_id, uacr_session, agent_session, time.time()),
            )
            self._db.commit()
            return uacr_session, agent_session

    def new_turn(self, agent_id: str, uacr_session: str, user_text: str) -> str:
        turn_id = f"turn_{uuid.uuid4().hex[:10]}"
        with self._lock:
            self._db.execute(
                "INSERT INTO turns (turn_id, ts, agent_id, uacr_session, user_text) "
                "VALUES (?,?,?,?,?)",
                (turn_id, time.time(), agent_id, uacr_session, user_text),
            )
            self._db.commit()
        return turn_id

    def finish_turn(self, turn_id: str, status: str, final_text: Optional[str]) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE turns SET status=?, final_text=? WHERE turn_id=?",
                (status, final_text, turn_id),
            )
            self._db.commit()

    def close(self) -> None:
        self._db.close()
