# Gold Intel shared-sales collector

A small Cloudflare Worker (free plan) that pools auction **sales** from Gold Intel users who opt in.
Blizzard's API shows what is listed, never what sold; each player only learns their own sales from auction
mail. Pooled, they give real sell-through and real sale prices per house.

## What it stores and publishes
- **Stored:** per random install id (no account, no name), per house, item and UTC day: units sold and gross
  copper. A re-upload replaces that row. Registrations are rate-limited per network using an HMAC of the IP;
  no IP address is stored. Rows older than 35 days are deleted daily.
- **Published** (`GET /v1/sales/<house>?days=14`): per item and day, only when **2 or more** different
  installs sold it (`MIN_CONTRIBUTORS` in wrangler.toml; at 2, each of two sharers can work out the other's
  sales for that item and day, so raise it to 3 once more players share): how many installs, the units they sold together (a floor of the
  market's sales), and the median / lowest / highest of each install's own average unit price (one vote per
  install, so one big seller can't move it).

### Gap scans
Blizzard's API updates each house about once an hour. Between updates, a player's addon scan is fresher.
- **Stored:** per install, house and item, the newest addon scan point (lowest unit price, units listed,
  listings, when) from players who tick **Share my gap scans** (off by default). A scan is accepted only when it
  was taken `GAP_MIN_MINUTES` (20) or more after the newest Blizzard update of that house, the newer of what the
  upload says and what any earlier upload reported; otherwise the answer is 409 "not in a gap". Deleted after a day.
- **Published** (`GET /v1/scans/<house>`): per item, only points newer than that Blizzard update (at most 3 hours
  old): how many installs saw it, the median / lowest / highest of their lowest prices and the median units.
  Auction listings are public, so one install is enough (`MIN_SCAN_CONTRIBUTORS` = 1); the app shows how many
  players saw it and never uses a pooled point in place of your own data.

**Updating an existing collector** (new tables and routes for gap scans): `cd collector`,
`npx wrangler d1 execute goldintel-shared --remote --file=schema.sql`, then `npx wrangler deploy`. The schema
only adds tables (`CREATE TABLE IF NOT EXISTS`), so the shared sales already stored stay.

## Deploy (about 10 minutes, free)
Needs Node.js 18+ and a free Cloudflare account (https://dash.cloudflare.com/sign-up).

**One command** (Mac/Linux Terminal; it signs you in through the browser once, then does everything below and
prints the address):
```sh
curl -fsSLo /tmp/gi-setup.sh https://raw.githubusercontent.com/jjansendev/forever-gold-intelligence/main/collector/setup.sh && bash /tmp/gi-setup.sh
```

Or by hand:

```sh
cd collector
npx wrangler login                                   # opens the browser once
npx wrangler d1 create goldintel-shared              # prints a database_id
#   paste that id into wrangler.toml (database_id = "...")
npx wrangler d1 execute goldintel-shared --remote --file=schema.sql
npx wrangler secret put TOKEN_KEY                    # paste a long random string (keep it secret)
npx wrangler deploy                                  # prints https://goldintel-shared.<you>.workers.dev
```

Then in Gold Intel: **Settings → Shared sales**, paste that address, Save. Each user who wants to contribute
ticks **Share my sales**; everyone with the address gets the pooled totals. Once it's deployed, the address can be
built into the app as the default so users only tick the box.

Check it: `https://goldintel-shared.<you>.workers.dev/v1/health` → `{"ok":true,"format":1}`.

## Limits (free plan)
100,000 requests/day and 5 GB of D1 storage: an install makes about 2 requests per hour per house it
trades on for sales, plus one gap-scan download per house every 10 minutes (and an upload per scan in a gap),
so about 10 per hour per house: this covers a hundred or so active users. `MAX_UPLOADS_PER_DAY` (48), `MAX_SCAN_UPLOADS_PER_DAY` (96, default) and
`MAX_REGISTRATIONS_PER_DAY` (5 per network) in `wrangler.toml` keep one install from flooding it.

## Test
`npm test` (Node 22+, uses node:sqlite in place of D1).
