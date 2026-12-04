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
