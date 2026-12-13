#!/bin/bash
# Gold Intel — one-time installer for macOS. Double-click it.
#  • installs a background service (LaunchAgent) that starts at login, restarts if it crashes,
#    serves the dashboard on http://127.0.0.1:8765 and imports GoldIntel.lua automatically
#  • builds "Gold Intel.app" (Applications): native WebKit window, own icon
#  • offers to install the in-game addon
# Run it again any time (e.g. after moving the folder). Undo with macos/uninstall.command.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
LABEL="com.goldintel.server"
STATE="$HOME/Library/Application Support/GoldIntel"
LOGS="$HOME/Library/Logs/GoldIntel"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAIN="gui/$(id -u)"
export PATH="/opt/homebrew/bin:/usr/local/bin:/Library/Frameworks/Python.framework/Versions/Current/bin:$PATH"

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
say()  { printf '\033[1;33m[Gold Intel]\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31m[Gold Intel]\033[0m %s\n' "$*"; read -r -p "Press Return to close." _; exit 1; }

[ "$(uname)" = "Darwin" ] || fail "This installer is for macOS."
[ -d "$REPO/core/goldintel" ] || fail "Run this from the macos folder inside the Gold Intel repo."

# 1. Python 3.11+
PY=""
for c in python3.13 python3.12 python3.11 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
    PY="$(command -v "$c")"; break
  fi
done
[ -n "$PY" ] || fail "Python 3.11+ is required: https://www.python.org/downloads/ (or: brew install python)"
say "Python: $("$PY" --version)"

mkdir -p "$STATE" "$LOGS" "$HOME/Library/LaunchAgents" || fail "Cannot create folders in ~/Library"

# 2. WoW folder + addon
WOW=""
for cand in "/Applications/World of Warcraft/_forever_" "$HOME/Applications/World of Warcraft/_forever_" \
            "/Applications/Games/World of Warcraft/_forever_"; do
  [ -d "$cand" ] && { WOW="$cand"; break; }
done
if [ -z "$WOW" ]; then
  say "World of Warcraft/_forever_ not found. Drag the _forever_ folder here and press Return (or just Return to skip):"
  read -r WOW
  WOW="${WOW%/}"; WOW="${WOW%\'}"; WOW="${WOW#\'}"; WOW="$(printf '%s' "$WOW" | sed 's/\\ / /g')"
fi
if [ -n "$WOW" ] && [ -d "$WOW" ]; then
  printf '%s' "$WOW" > "$STATE/wow-dir"
  say "WoW: $WOW"
  if ! diff -rq -x GoldIntelData.lua "$REPO/addon/GoldIntel" "$WOW/Interface/AddOns/GoldIntel" >/dev/null 2>&1; then
    read -r -p "[Gold Intel] Install/update the in-game addon? [Y/n] " ans
    case "$ans" in [nN]*) ;; *) swap_addon "$REPO/addon/GoldIntel" "$WOW/Interface/AddOns" \
      && say "Addon installed (fully restart WoW to load it)." || say "The addon couldn't be copied; the old one is unchanged." ;; esac
  fi
else
  WOW=""
  say "Skipping addon install; the service will keep looking for the WoW folder."
fi

# 3. Private settings file for optional secrets (Blizzard API, AI provider)
ENVF="$STATE/settings.env"
if [ ! -f "$ENVF" ]; then
  (umask 077; cat > "$ENVF") <<'EOF'   # private from the first byte (GI-085)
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
EOF
fi
chmod 600 "$ENVF"

# 4. LaunchAgent (written with plistlib so paths with spaces/quotes are escaped correctly)
"$PY" - "$PLIST" "$PY" "$REPO" "$STATE" "$LOGS" "$WOW" "$PATH" <<'EOF' || fail "Could not write the service definition."
import plistlib, sys
plist, py, repo, state, logs, wow, path = sys.argv[1:8]
env = {"GOLDINTEL_DB": f"{state}/goldintel.db", "GOLDINTEL_ENV_FILE": f"{state}/settings.env",
       "GOLDINTEL_AUTOWATCH": "1", "PATH": path, "PYTHONUNBUFFERED": "1",
       # the service writes server.log itself: timestamps, rotation (2 MB x 5), secrets masked (GI-079)
       "GOLDINTEL_LOG_FILE": f"{logs}/server.log"}
if wow:
    env["GOLDINTEL_WOW_DIR"] = wow
with open(plist, "wb") as f:
    plistlib.dump({
        "Label": "com.goldintel.server",
        "ProgramArguments": [py, "-m", "goldintel.cli", "serve", "--watch", "--host", "127.0.0.1", "--port", "8765"],
        "WorkingDirectory": f"{repo}/core",
        "EnvironmentVariables": env,
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        # Interactive: no CPU or disk throttling. Background made macOS throttle the server's disk I/O, and every
        # query crawled on a big database (0.26.x; goldintel/priority.py also undoes it for older installs)
        "ProcessType": "Interactive",
        "StandardOutPath": f"{logs}/console.log",       # crashes before logging starts, prints
        "StandardErrorPath": f"{logs}/console.log",
    }, f)
EOF
plutil -lint "$PLIST" >/dev/null || fail "Service definition is invalid."
launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null
launchctl bootstrap "$DOMAIN" "$PLIST" || fail "Could not start the service (see $LOGS/server.log)."
git -C "$REPO" rev-parse HEAD > "$STATE/running-commit" 2>/dev/null
say "Background service installed (starts at login)."

# 5. Gold Intel.app
APPDIR="/Applications"; [ -w "$APPDIR" ] || APPDIR="$HOME/Applications"
mkdir -p "$APPDIR"
APP="$APPDIR/Gold Intel.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
sed -e "s#__REPO__#$(printf '%s' "$REPO" | sed 's/[#&]/\\&/g')#" \
    -e "s#__PY__#$(printf '%s' "$PY" | sed 's/[#&]/\\&/g')#" "$HERE/app-launcher.sh" > "$APP/Contents/Resources/prelaunch.sh"
chmod +x "$APP/Contents/Resources/prelaunch.sh"
# Native window app (WebKit, ~200 KB). Needs Apple's Command Line Tools (the same ones git uses).
NATIVE=0
if xcrun --find swiftc >/dev/null 2>&1; then
  say "Building the Gold Intel app (takes ~30 seconds the first time)…"
  if xcrun swiftc -O -o "$APP/Contents/MacOS/GoldIntel" "$HERE/GoldIntelApp.swift" \
       -framework Cocoa -framework WebKit 2>"$LOGS/app-build.log"; then
    NATIVE=1
  else
    say "(native app build failed — details in $LOGS/app-build.log; using the browser window instead)"
  fi
else
  say "(Swift compiler not found — run 'xcode-select --install' and re-run this installer for the native app; using the browser window for now)"
fi
if [ "$NATIVE" = 0 ]; then
  cp "$APP/Contents/Resources/prelaunch.sh" "$APP/Contents/MacOS/GoldIntel"
  chmod +x "$APP/Contents/MacOS/GoldIntel"
fi
"$PY" - "$APP/Contents/Info.plist" "$REPO/addon/GoldIntel/GoldIntel.toc" <<'EOF'
import plistlib, re, sys
# one version source (GI-083): the addon's TOC line "## Version: X.Y.Z"
m = re.search(r"^## Version:\s*(\S+)", open(sys.argv[2], encoding="utf-8").read(), re.M)
ver = m.group(1) if m else "0.0.0"
with open(sys.argv[1], "wb") as f:
    plistlib.dump({
        "CFBundleName": "Gold Intel", "CFBundleDisplayName": "Gold Intel",
        "CFBundleIdentifier": "com.goldintel.app", "CFBundleExecutable": "GoldIntel",
        "CFBundleIconFile": "GoldIntel", "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": ver, "CFBundleVersion": ver,
        "LSMinimumSystemVersion": "11.0", "NSHighResolutionCapable": True,
        "NSPrincipalClass": "NSApplication",
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
    }, f)
EOF
ICONSET="$(mktemp -d)/GoldIntel.iconset"; mkdir -p "$ICONSET"
for s in 16 32 128 256 512; do
  sips -z $s $s "$HERE/icon.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  d=$((s * 2)); sips -z $d $d "$HERE/icon.png" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/GoldIntel.icns" || say "(icon conversion failed; the app still works)"
touch "$APP"
codesign --force --deep -s - "$APP" >/dev/null 2>&1 || true   # ad-hoc signature so macOS runs it cleanly
say "Created $APP"

say "Done. Opening Gold Intel… (tip: drag it to your Dock)"
open "$APP"
sleep 1
