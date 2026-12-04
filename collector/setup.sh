#!/usr/bin/env bash
# One-command setup of the Gold Intel shared-sales collector on your Cloudflare account (free plan).
#   bash setup.sh              (from the collector/ folder of the repo), or
#   curl -fsSLo /tmp/gi-setup.sh https://raw.githubusercontent.com/jjansendev/forever-gold-intelligence/main/collector/setup.sh && bash /tmp/gi-setup.sh
# It signs you in to Cloudflare (a browser window, once), creates the D1 database, applies schema.sql,
# makes a random signing key ON THIS COMPUTER and stores it as a Cloudflare secret (it is never printed or
# saved anywhere else), deploys the Worker and prints its address. Safe to run again: existing pieces are reused.
set -euo pipefail

RAW="https://raw.githubusercontent.com/jjansendev/forever-gold-intelligence/main/collector"
DB_NAME="goldintel-shared"

say() { printf '\n\033[1;33m==> %s\033[0m\n' "$*"; }
die() { printf '\n\033[1;31mStopped: %s\033[0m\n' "$*" >&2; exit 1; }

command -v node >/dev/null 2>&1 || die "Node.js is not installed. Install it from https://nodejs.org (LTS), then run this again."
command -v npx >/dev/null 2>&1 || die "npx is missing (it comes with Node.js)."
command -v openssl >/dev/null 2>&1 || die "openssl is missing."

# Work in the collector folder: this one if we're in it, else a fresh copy in ~/goldintel-collector
if [ ! -f wrangler.toml ] || [ ! -f src/index.js ]; then
  DIR="$HOME/goldintel-collector"
  say "Downloading the collector into $DIR"
  mkdir -p "$DIR/src"
  cd "$DIR"
  for f in wrangler.toml schema.sql src/index.js package.json; do
    curl -fsSL "$RAW/$f" -o "$f" || die "couldn't download $f"
  done
fi

WR="npx --yes wrangler@4"

say "Signing in to Cloudflare (a browser window opens; approve it, then come back here)"
if ! $WR whoami 2>/dev/null | grep -qi "associated with the email\|You are logged in"; then
  $WR login
fi
$WR whoami | grep -i "email\|account" || true

say "Creating the database ($DB_NAME), or reusing it"
DB_ID=$($WR d1 list --json 2>/dev/null | node -e '
  let s = ""; process.stdin.on("data", d => s += d).on("end", () => {
    try { const l = JSON.parse(s); const d = l.find(x => x.name === process.argv[1]); if (d) console.log(d.uuid); } catch {}
  });' "$DB_NAME" || true)
if [ -z "$DB_ID" ]; then
  OUT=$($WR d1 create "$DB_NAME" 2>&1) || { echo "$OUT"; die "couldn't create the database"; }
  DB_ID=$(printf '%s' "$OUT" | grep -oE '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}' | head -1)
fi
[ -n "$DB_ID" ] || die "couldn't read the database id"
echo "database id: $DB_ID"
# put the id into wrangler.toml (the placeholder, or a previous id)
node -e '
  const fs = require("fs"); const p = "wrangler.toml";
  fs.writeFileSync(p, fs.readFileSync(p, "utf8").replace(/database_id = "[^"]*"/, `database_id = "${process.argv[1]}"`));' "$DB_ID"

say "Creating the tables"
$WR d1 execute "$DB_NAME" --remote --file=schema.sql >/dev/null
echo "tables ready"

say "Deploying the Worker (first time: Cloudflare may ask you to pick a workers.dev subdomain; answer here)"
$WR deploy || die "deploy failed (if it asked for a workers.dev subdomain, register one at dash.cloudflare.com -> Workers, then run this again)"
# again, quietly, to read the address (no questions the second time)
OUT=$($WR deploy 2>&1) || { echo "$OUT"; die "deploy failed"; }
URL=$(printf '%s' "$OUT" | grep -oE 'https://[A-Za-z0-9.-]+\.workers\.dev' | head -1)
[ -n "$URL" ] || { echo "$OUT"; die "deployed, but couldn't read its address from the output above"; }

say "Setting the signing key (made here, never shown)"
if $WR secret list 2>/dev/null | grep -q 'TOKEN_KEY'; then
  echo "TOKEN_KEY already set: kept (changing it would sign every install out)"
else
  openssl rand -hex 32 | $WR secret put TOKEN_KEY >/dev/null || die "couldn't set TOKEN_KEY"
  echo "TOKEN_KEY set"
fi

say "Checking it"
sleep 3
curl -fsS "$URL/v1/health" && echo

printf '\n\033[1;32mDone. Your collector address:\033[0m\n\n    %s\n\n' "$URL"
echo "Paste it into Gold Intel: Settings -> Shared sales -> Save. (Send it to Claude to make it the app's default.)"
