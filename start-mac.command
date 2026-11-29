#!/bin/bash
# Gold Intel — double-click to start on macOS.
# Starts the dashboard with its SavedVariables watcher, opens your browser, and stops it
# when you close this window or press Ctrl-C. Written for macOS's bash 3.2 (no bash 4 features).
#
# Optional overrides (export before running, or edit here):
#   GOLDINTEL_WOW_DIR   path to the Forever client folder (default: auto-detect ..._forever_)
#   GOLDINTEL_SV        full path to GoldIntel.lua (default: newest one under WTF/Account)
#   GOLDINTEL_DB        database path (default: ~/Library/Application Support/GoldIntel/goldintel.db)
#   GOLDINTEL_PORT      dashboard port (default: 8765)

set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
PORT="${GOLDINTEL_PORT:-8765}"
DATA_DIR="$HOME/Library/Application Support/GoldIntel"
export GOLDINTEL_DB="${GOLDINTEL_DB:-$DATA_DIR/goldintel.db}"
# Finder-launched scripts don't load your shell profile, so add the usual Python locations.
export PATH="/opt/homebrew/bin:/usr/local/bin:/Library/Frameworks/Python.framework/Versions/Current/bin:$PATH"

say()  { printf '\033[1;33m[Gold Intel]\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31m[Gold Intel]\033[0m %s\n' "$*"; echo; read -r -p "Press Return to close." _; exit 1; }

# ── 1. Python 3.11+ ────────────────────────────────────────────────────────
PY=""
for c in python3.13 python3.12 python3.11 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
    PY="$(command -v "$c")"; break
  fi
done
[ -n "$PY" ] || fail "Python 3.11 or newer is required. Install it from https://www.python.org/downloads/ (or: brew install python), then double-click this file again."
say "Using $("$PY" --version) at $PY"

mkdir -p "$DATA_DIR" || fail "Cannot create $DATA_DIR"
say "Database: $GOLDINTEL_DB"
# Private settings (Blizzard API, AI keys): same file the installed app uses.
export GOLDINTEL_ENV_FILE="$DATA_DIR/settings.env"
if [ ! -f "$GOLDINTEL_ENV_FILE" ]; then
  cat > "$GOLDINTEL_ENV_FILE" <<'EOF2'
# Gold Intel private settings (only your user can read this file).
# Optional: hourly Blizzard auction data without scanning in game (https://develop.battle.net)
#BLIZZARD_CLIENT_ID=
#BLIZZARD_CLIENT_SECRET=
#GOLDINTEL_SYNC_MINUTES=60
# Optional free key from everloot.app (faster position/vendor downloads):
#EVERLOOT_API_KEY=
# Optional: AI advisor model
#GOLDINTEL_LLM_PROVIDER=anthropic
#ANTHROPIC_API_KEY=
EOF2
  say "Created $GOLDINTEL_ENV_FILE (add Blizzard API credentials there)"
fi
chmod 600 "$GOLDINTEL_ENV_FILE"

# ── 2. Find the WoW: Forever folder ────────────────────────────────────────
WOW="${GOLDINTEL_WOW_DIR:-}"
if [ -z "$WOW" ]; then
  for cand in "/Applications/World of Warcraft/_forever_" "$HOME/Applications/World of Warcraft/_forever_" \
              "/Applications/Games/World of Warcraft/_forever_"; do
    if [ -d "$cand" ]; then WOW="$cand"; break; fi
  done
fi
if [ -z "$WOW" ] || [ ! -d "$WOW" ]; then
  say "Could not find your World of Warcraft/_forever_ folder."
  say "In Battle.net: gear icon next to Play -> Show in Finder, then drag the _forever_ folder onto this window and press Return"
  read -r -p "(or just press Return to start the dashboard without the watcher): " WOW
  WOW="${WOW%/}"; WOW="${WOW%\'}"; WOW="${WOW#\'}"; WOW="$(echo "$WOW" | sed 's/\\ / /g')"
fi

# Install an addon folder atomically (GI-063): copy beside the old one, carry over the prices file the
# app wrote (GoldIntelData.lua), then swap by rename. A failure leaves the old addon as it was.
swap_addon() {  # $1 = source GoldIntel folder, $2 = the AddOns folder
  local src="$1" dir="$2"
  /bin/mkdir -p "$dir" || return 1
  /bin/rm -rf "$dir/GoldIntel.new" "$dir/GoldIntel.old"
  /bin/cp -R "$src" "$dir/GoldIntel.new" || { /bin/rm -rf "$dir/GoldIntel.new"; return 1; }
  [ -f "$dir/GoldIntel/GoldIntelData.lua" ] && /bin/cp -p "$dir/GoldIntel/GoldIntelData.lua" "$dir/GoldIntel.new/GoldIntelData.lua"
  if [ -d "$dir/GoldIntel" ]; then /bin/mv "$dir/GoldIntel" "$dir/GoldIntel.old" || { /bin/rm -rf "$dir/GoldIntel.new"; return 1; }; fi
  /bin/mv "$dir/GoldIntel.new" "$dir/GoldIntel" || { /bin/mv "$dir/GoldIntel.old" "$dir/GoldIntel"; return 1; }
  /bin/rm -rf "$dir/GoldIntel.old"
}

# ── 3. Install or update the addon ─────────────────────────────────────────
if [ -n "$WOW" ] && [ -d "$WOW" ]; then
  ADDONS="$WOW/Interface/AddOns"
  SRC="$HERE/addon/GoldIntel"
  if [ ! -d "$ADDONS/GoldIntel" ]; then
    read -r -p "[Gold Intel] The addon isn't installed. Install it into $ADDONS now? [Y/n] " ans
    case "$ans" in [nN]*) ;; *) swap_addon "$SRC" "$ADDONS" && say "Addon installed. Fully restart WoW to load it." ;; esac
  elif ! diff -rq -x GoldIntelData.lua "$SRC" "$ADDONS/GoldIntel" >/dev/null 2>&1; then
    read -r -p "[Gold Intel] A newer addon version is in this repo. Update the installed copy? [Y/n] " ans
    case "$ans" in [nN]*) ;; *) swap_addon "$SRC" "$ADDONS" && say "Addon updated. Fully restart WoW to load it." ;; esac
  fi
fi

# ── 4. Find GoldIntel.lua ──────────────────────────────────────────────────
SV="${GOLDINTEL_SV:-}"
if [ -z "$SV" ] && [ -n "$WOW" ] && [ -d "$WOW/WTF/Account" ]; then
  shopt -s nullglob
  newest=""
  for f in "$WOW"/WTF/Account/*/SavedVariables/GoldIntel.lua; do
    if [ -z "$newest" ] || [ "$f" -nt "$newest" ]; then newest="$f"; fi
  done
  if [ -n "$newest" ]; then
    SV="$newest"
  else
    # Not written yet (it appears after your first logout or /reload with the addon enabled).
    for d in "$WOW"/WTF/Account/*/; do
      case "$d" in *SavedVariables*) continue ;; esac
      if [ -d "${d}SavedVariables" ]; then SV="${d}SavedVariables/GoldIntel.lua"; break; fi
    done
  fi
  shopt -u nullglob
fi

# ── 5. Start everything ────────────────────────────────────────────────────
cd "$HERE/core" || fail "Can't find the core folder next to this script."
PIDS=""
cleanup() {
  trap - INT TERM EXIT
  say "Stopping..."
  for p in $PIDS; do kill "$p" 2>/dev/null; done
  wait 2>/dev/null
  say "Stopped. You can close this window."
}
trap cleanup INT TERM EXIT

port_busy() { "$PY" - "$1" <<'EOF'
import socket, sys
s = socket.socket()
try:
    s.bind(("127.0.0.1", int(sys.argv[1]))); print("free")
except OSError:
    print("busy")
finally:
    s.close()
EOF
}
healthy() { curl -s -m 2 "http://127.0.0.1:$1/healthz" 2>/dev/null | grep -q '"ok"'; }
# The dashboard needs a one-time sign-in link (GB-042): open a private page that forwards to it (the link
# itself never goes on a command line, where other users could read it with ps).
open_dashboard() {
  local page
  page="$(cd "$HERE/core" && "$PY" -m goldintel.api.localauth --db "$GOLDINTEL_DB" --port "$PORT" --page 2>/dev/null)"
  case "$page" in file://*) open "$page" ;; *) open "http://127.0.0.1:$PORT/" ;; esac
}

if [ "$(port_busy "$PORT")" = "busy" ]; then
  if healthy "$PORT"; then
    say "Gold Intel is already running on port $PORT; opening it."
    command -v open >/dev/null && open_dashboard
    trap - INT TERM EXIT; exit 0
  fi
  fail "Port $PORT is used by another program. Set GOLDINTEL_PORT to another number and try again."
fi

# The server's own watcher (serve --watch: companion/autowatch.py) imports every WoW account's
# GoldIntel.lua, waits for WoW to finish writing a file and retries a half-written one (GB-040; the
# separate `cli watch` process stopped for good at the first half-written save).
[ -n "$WOW" ] && [ -d "$WOW" ] && export GOLDINTEL_WOW_DIR="$WOW"
if [ -n "$SV" ]; then
  say "Watching: $SV (and the other accounts' files in the same WoW folder)"
  [ -f "$SV" ] || say "(It doesn't exist yet: log in with the addon enabled, then log out or /reload.)"
else
  say "No SavedVariables found yet; the dashboard watches for it. You can still import files under Settings."
fi
"$PY" -m goldintel.cli serve --host 127.0.0.1 --port "$PORT" --watch &
PIDS="$PIDS $!"

for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
  if healthy "$PORT"; then break; fi
  sleep 0.5
done
healthy "$PORT" || fail "The dashboard did not start. Scroll up for the error."
say "Dashboard: http://127.0.0.1:$PORT/   (close this window or press Ctrl-C to stop)"
command -v open >/dev/null && open_dashboard
wait
