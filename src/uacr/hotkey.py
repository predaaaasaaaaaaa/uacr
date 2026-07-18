"""Global push-to-talk hotkey via X11 (pynput).

Works without privileges because the session is X11 (verified on this
machine: XDG_SESSION_TYPE=x11). On Wayland this raises HotkeyUnavailable
with a remedy — see docs/07-risk-analysis.md R2.

Numpad handling: X11 reports numpad keys as distinct keysyms depending on
NumLock. We match both variants so "KP_0" works either way.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from typing import Callable, Optional, Set

logger = logging.getLogger("uacr.hotkey")


class HotkeyUnavailable(Exception):
    pass


# keysym values: KP_0..KP_9 (NumLock on) and their NumLock-off aliases.
_KP_ON = {f"KP_{i}": 0xFFB0 + i for i in range(10)}
_KP_OFF = {
    "KP_0": 0xFF9E,  # KP_Insert
    "KP_1": 0xFF9C,  # KP_End
    "KP_2": 0xFF99,  # KP_Down
    "KP_3": 0xFF9B,  # KP_Next
    "KP_4": 0xFF96,  # KP_Left
    "KP_5": 0xFF9D,  # KP_Begin
    "KP_6": 0xFF98,  # KP_Right
    "KP_7": 0xFF95,  # KP_Home
    "KP_8": 0xFF97,  # KP_Up
    "KP_9": 0xFF9A,  # KP_Prior
}
# NumLock-OFF, a numpad key is delivered by pynput as a named Key enum member,
# NOT as its keysym vk. This is the *clean, unambiguous* form (e.g. Numpad-0 =>
# Key.insert). Empirically, on X11/pynput a numpad press most often arrives as
# either this Key enum (NumLock off) or a bare digit char (NumLock on, vk=None)
# — never the keypad keysym vk. The matcher must accept all three.
_KP_OFF_KEYNAME = {
    "KP_0": "insert",
    "KP_1": "end",
    "KP_2": "down",
    "KP_3": "page_down",
    "KP_4": "left",
    "KP_6": "right",
    "KP_7": "home",
    "KP_8": "up",
    "KP_9": "page_up",
    # KP_5 (Begin/Clear) has no portable pynput Key member; matched via vk/char.
}


class HotkeyListener:
    """Calls on_press()/on_release() (thread-safe into the loop) for one key."""

    def __init__(
        self,
        key_name: str,
        loop: asyncio.AbstractEventLoop,
        on_press: Callable[[], None],
        on_release: Callable[[], None],
    ):
        self.key_name = key_name
        self._loop = loop
        self._on_press = on_press
        self._on_release = on_release
        self._down = False
        self._listener = None
        self._match_vks: Set[int] = set()
        self._match_keys: Set = set()      # pynput Key enum members
        self._match_chars: Set[str] = set()
        self._digit_ambiguous = False      # True when matching a bare numpad digit

    def _resolve(self, keyboard) -> None:
        name = self.key_name.strip()
        upper = name.upper()
        if upper in _KP_ON:
            # A numpad key can reach pynput in three shapes depending on NumLock
            # and layout; accept every one so it fires regardless of state:
            #   NumLock ON  -> KeyCode(char='<digit>', vk=None)   (the common case)
            #   NumLock OFF -> Key.<insert|end|down|...>          (clean, unambiguous)
            #   some setups -> KeyCode(vk=<KP keysym>)
            self._match_vks = {_KP_ON[upper], _KP_OFF[upper]}
            self._match_chars = {upper.split("_")[1]}   # e.g. "0"
            self._digit_ambiguous = True
            keyname = _KP_OFF_KEYNAME.get(upper)
            if keyname:
                member = getattr(keyboard.Key, keyname, None)
                if member is not None:
                    self._match_keys = {member}
            return
        if len(name) == 1:
            self._match_chars = {name.lower()}
            return
        try:
            self._match_keys = {getattr(keyboard.Key, name.lower())}
        except AttributeError:
            raise HotkeyUnavailable(
                f"unknown hotkey {name!r}: use KP_0..KP_9, a single character, "
                f"or a pynput key name like f9 / scroll_lock / pause"
            )

    def _matches(self, key) -> bool:
        vk = getattr(key, "vk", None)
        if vk is not None and vk in self._match_vks:
            return True
        if any(key == member for member in self._match_keys):
            return True
        ch = getattr(key, "char", None)
        if ch and ch.lower() in self._match_chars:
            return True
        return False

    def start(self) -> None:
        if not os.environ.get("DISPLAY"):
            raise HotkeyUnavailable(
                "no DISPLAY — the hotkey listener needs the X11 session. "
                "Run uacr as a user service inside the graphical session, or use "
                "POST /simulate for keyboard-less operation."
            )
        try:
            from pynput import keyboard
        except Exception as exc:  # noqa: BLE001
            raise HotkeyUnavailable(f"pynput unavailable: {exc}") from exc

        self._resolve(keyboard)

        def _press(key):
            if self._matches(key) and not self._down:
                self._down = True
                self._loop.call_soon_threadsafe(self._on_press)

        def _release(key):
            if self._matches(key) and self._down:
                self._down = False
                self._loop.call_soon_threadsafe(self._on_release)

        self._listener = keyboard.Listener(on_press=_press, on_release=_release)
        self._listener.daemon = True
        self._listener.start()
        # Fail fast if the X connection died inside the listener thread.
        time.sleep(0.3)
        if not self._listener.is_alive():
            raise HotkeyUnavailable("X11 key listener failed to start (listener thread died)")
        logger.info(
            "hotkey listener active: %s (hold to talk) — matching vks=%s keys=%s chars=%s",
            self.key_name, sorted(self._match_vks),
            sorted(str(k) for k in self._match_keys), sorted(self._match_chars),
        )
        if self._digit_ambiguous and self._match_chars:
            logger.warning(
                "hotkey %s falls back to the bare digit %s when NumLock is ON — in "
                "that state the main-row '%s' key also triggers push-to-talk. For a "
                "conflict-free key, turn NumLock OFF (then it binds to the dedicated "
                "Insert/nav keysym) or set hotkey.key to f9 / pause / scroll_lock.",
                self.key_name, sorted(self._match_chars),
                next(iter(self._match_chars)),
            )

    def stop(self) -> None:
        if self._listener:
            self._listener.stop()
            self._listener = None
