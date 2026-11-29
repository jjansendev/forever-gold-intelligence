#!/bin/bash
# Executable inside "Gold Intel.app". Makes sure the background service is running (and running
# the current code), offers to update the in-game addon, then opens the dashboard in its own window.
# __REPO__ is filled in by macos/install.command.
# With --prepare (used by the native app) it only starts/updates things and exits; the app shows the window.
REPO="__REPO__"
PY="__PY__"          # the Python the service runs with (filled in by install.command)
LABEL="com.goldintel.server"
PORT="8765"
URL="http://127.0.0.1:$PORT/"
STATE="$HOME/Library/Application Support/GoldIntel"
LOG="$HOME/Library/Logs/GoldIntel/server.log"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAIN="gui/$(id -u)"

dialog() { /usr/bin/osascript -e "display dialog \"$1\" with title \"Gold Intel\" buttons {\"OK\"} default button 1 with icon caution" >/dev/null 2>&1; }
ask()    { /usr/bin/osascript -e "button returned of (display dialog \"$1\" with title \"Gold Intel\" buttons {\"Not now\", \"$2\"} default button 2)" 2>/dev/null; }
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
healthy() { /usr/bin/curl -s -m 2 "http://127.0.0.1:$PORT/healthz" 2>/dev/null | grep -q '"ok"'; }

[ -d "$REPO/core/goldintel" ] || { dialog "Gold Intel's files were moved or deleted ($REPO). Run macos/install.command again from the new location."; exit 1; }
[ -f "$PLIST" ] || { dialog "The Gold Intel service isn't installed. Run macos/install.command."; exit 1; }

# Make sure the service is loaded.
/bin/launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1 || /bin/launchctl bootstrap "$DOMAIN" "$PLIST" 2>/dev/null

# Restart the service if the code changed since it started (e.g. after `git pull`),
# or if settings.env was edited since then (new API keys, sync interval, ...).
HEAD="$(/usr/bin/git -C "$REPO" rev-parse HEAD 2>/dev/null || echo none)"
if [ "$HEAD" != "$(cat "$STATE/running-commit" 2>/dev/null)" ] || [ "$STATE/settings.env" -nt "$STATE/running-commit" ]; then
  /bin/launchctl kickstart -k "$DOMAIN/$LABEL" 2>/dev/null
  echo "$HEAD" > "$STATE/running-commit"
fi

# Offer to update the in-game addon when the repo has a newer copy.
WOW="$(cat "$STATE/wow-dir" 2>/dev/null)"
if [ -n "$WOW" ] && [ -d "$WOW/Interface/AddOns/GoldIntel" ] && \
   ! /usr/bin/diff -rq -x GoldIntelData.lua "$REPO/addon/GoldIntel" "$WOW/Interface/AddOns/GoldIntel" >/dev/null 2>&1; then
  if [ "$(ask "A newer version of the Gold Intel addon is available. Update it now? Restart WoW afterwards." "Update addon")" = "Update addon" ]; then
    swap_addon "$REPO/addon/GoldIntel" "$WOW/Interface/AddOns" || dialog "The addon couldn't be updated; the old one is still installed."
  fi
fi

[ "$1" = "--prepare" ] && exit 0

for _ in $(seq 1 40); do healthy && break; sleep 0.25; done
healthy || { dialog "Gold Intel didn't start. Details are in $LOG"; /usr/bin/open -a Console "$LOG" 2>/dev/null; exit 1; }

# The dashboard needs a one-time sign-in link (GB-042). It goes through a private (0600) page in $STATE that
# forwards to it, so the link never appears on a command line other users could read with ps.
OPEN="$URL"
if [ -x "$PY" ] || command -v "$PY" >/dev/null 2>&1; then
  PAGE="$(cd "$REPO/core" && "$PY" -m goldintel.api.localauth --db "$STATE/goldintel.db" --port "$PORT" --page 2>/dev/null)"
  case "$PAGE" in file://*) OPEN="$PAGE" ;; esac
fi

# Open the dashboard in a standalone window when a Chromium browser is installed, else the default browser.
for b in "Google Chrome" "Microsoft Edge" "Brave Browser"; do
  if [ -d "/Applications/$b.app" ]; then
    /usr/bin/open -na "$b" --args --app="$OPEN" --window-size=1440,960 && exit 0
  fi
done
/usr/bin/open "$OPEN"
