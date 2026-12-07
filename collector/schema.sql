-- Gold Intel shared-sales collector (Cloudflare D1). Apply with:
--   npx wrangler d1 execute goldintel-shared --remote --file=schema.sql

-- One row per install per house per item per UTC day: that install's own auction sales.
-- A re-upload replaces the row, so sending the same days again never adds up.
CREATE TABLE IF NOT EXISTS contribution (
  install     TEXT NOT NULL,          -- random install id (from /v1/register), not tied to any account
  market      TEXT NOT NULL,          -- forever.us.pvp.neutral, ...
  item_key    TEXT NOT NULL,          -- item id as text
  day         INTEGER NOT NULL,       -- UTC epoch day of the sale mail
  units       INTEGER NOT NULL,
  gross       INTEGER NOT NULL,       -- copper, before the AH cut
  received_at INTEGER NOT NULL,       -- ms
  PRIMARY KEY (install, market, item_key, day)
);
CREATE INDEX IF NOT EXISTS ix_contribution_market_day ON contribution (market, day);

-- Uploads per install per UTC day (rate limit) and registrations per network per day (spam limit).
CREATE TABLE IF NOT EXISTS upload_count (
  install TEXT NOT NULL,
  day     INTEGER NOT NULL,
  n       INTEGER NOT NULL,
  PRIMARY KEY (install, day)
);
CREATE TABLE IF NOT EXISTS register_count (
  net_hash TEXT NOT NULL,             -- HMAC of the caller's IP address with the server key: no IPs stored
  day      INTEGER NOT NULL,
  n        INTEGER NOT NULL,
  PRIMARY KEY (net_hash, day)
);

-- Gap scans (format 1): the newest addon scan of each install per house and item, accepted only when it was
-- taken at least GAP_MIN_MINUTES after the newest Blizzard snapshot of that house (the gaps between Blizzard's
-- hourly updates). Listings on the auction house are public; nothing about the scanning character is sent.
CREATE TABLE IF NOT EXISTS scan_point (
  install     TEXT NOT NULL,
  market      TEXT NOT NULL,
  item_key    TEXT NOT NULL,
  observed_at INTEGER NOT NULL,       -- ms, when the scan saw it
  min_unit    INTEGER NOT NULL,       -- lowest unit buyout, copper
  units       INTEGER NOT NULL,       -- units listed
  listings    INTEGER NOT NULL,
  received_at INTEGER NOT NULL,
  PRIMARY KEY (install, market, item_key)
);
CREATE INDEX IF NOT EXISTS ix_scan_point_market_time ON scan_point (market, observed_at);

-- The newest Blizzard snapshot time any install has reported per house: a scan older than it is no gap.
CREATE TABLE IF NOT EXISTS market_blizzard (
  market      TEXT PRIMARY KEY,
  blizzard_at INTEGER NOT NULL
);
