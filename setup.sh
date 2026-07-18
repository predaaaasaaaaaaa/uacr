#!/usr/bin/env bash
# UACR auto-setup — idempotent; safe to re-run on an existing install.
#   git clone <repo> ~/uacr && cd ~/uacr && ./setup.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
cd "$ROOT"

say()  { printf '\n\033[1m== %s\033[0m\n' "$*"; }
fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }

say "prerequisites"
PY="${PYTHON:-python3}"
command -v "$PY" >/dev/null || fail "python3 not found (need >= 3.11)"
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
  || fail "python >= 3.11 required (found $("$PY" --version 2>&1))"
ldconfig -p 2>/dev/null | grep -q libportaudio \
  || echo "NOTE: libportaudio not found — mic capture needs it (e.g. sudo apt install libportaudio2)"
[ -n "${DISPLAY:-}" ] \
  || echo "NOTE: no \$DISPLAY — the global hotkey needs a graphical (X11) session"
echo "python OK"

say "python venv"
[ -x .venv/bin/python ] || "$PY" -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -e .
echo "deps OK"

say "config + workspace"
[ -f config/uacr.env ] || cp config/uacr.env.example config/uacr.env
chmod 600 config/uacr.env
mkdir -p state logs
echo "config/uacr.env (0600) + state/ + logs/ OK"

say "offline self-check (mock agent — full pipeline contract, no network)"
.venv/bin/python tests/conformance.py mock

say "systemd user service"
UNIT="$HOME/.config/systemd/user/uacr.service"
if [ -f "$UNIT" ]; then
  echo "existing unit left untouched: $UNIT"
else
  mkdir -p "$(dirname "$UNIT")"
  sed "s|{{UACR_ROOT}}|$ROOT|g; s|{{DISPLAY}}|${DISPLAY:-:0}|g" \
      systemd/uacr.service > "$UNIT"
  systemctl --user daemon-reload
  echo "installed: $UNIT"
fi

cat <<EOF

Setup done. Next:
  systemctl --user enable --now uacr     # start now + on every boot
  curl -s http://127.0.0.1:7477/health   # ok:true when the engine is up
  # then HOLD Numpad-0 and talk. Hotkey/voices/routing: config/uacr.yaml.

Notes:
- First hold lazily downloads the STT model (faster-whisper base, ~140MB, one-time).
- Agents: OpenClaw works out of the box (a running openclaw-gateway on :18789 is
  found automatically, token read from ~/.openclaw). Hermes needs the one-time
  enablement in README.md. ANY other agent can wire itself in — see the
  "Agent Integration Guide" section of README.md.
- Optional: loginctl enable-linger \$USER   # keep UACR alive after logout
EOF
