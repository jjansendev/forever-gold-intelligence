-- Forever Gold Intelligence schema v2
-- Conventions: money = INTEGER copper; timestamps = INTEGER unix milliseconds (UTC);
-- every fact row carries source + verification/confidence. Raw tables are append-only.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version     INTEGER PRIMARY KEY,
    applied_at  INTEGER NOT NULL
);

-- ── Markets ────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS market (
    market_id   TEXT PRIMARY KEY,                 -- forever.us.normal.alliance | forever.us.house-110 (provisional)
    region      TEXT NOT NULL CHECK (region IN ('us','eu','kr','tw','cn')),
    ruleset     TEXT,                             -- normal|pvp|rp|rppvp|NULL when unknown
    faction     TEXT CHECK (faction IN ('alliance','horde','neutral') OR faction IS NULL),
    house_type  TEXT NOT NULL CHECK (house_type IN ('faction','neutral','unknown')),
    provisional INTEGER NOT NULL DEFAULT 0,       -- 1 = identity not yet verified
    note        TEXT,
    realm       TEXT                              -- per-realm markets only (markets.py; setting markets.per_realm)
);

CREATE TABLE IF NOT EXISTS market_alias (
    source      TEXT NOT NULL,                    -- blizzard | ahfyi | addon | ...
    external_id TEXT NOT NULL,                    -- e.g. us:house:110 or forever.normal.alliance.us
    market_id   TEXT NOT NULL REFERENCES market(market_id),
    verified    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (source, external_id)
);

-- ── Items ──────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS item (
    item_id       INTEGER PRIMARY KEY,
    name          TEXT,
    quality       INTEGER,                        -- 0 poor .. 5 legendary
    item_level    INTEGER,
    required_level INTEGER,
    vendor_sell   INTEGER,                        -- copper, NULL = unknown
    stackable     INTEGER,
    is_commodity  INTEGER,
    class_id      INTEGER,                        -- client item class (7 = trade goods)
    subclass_id   INTEGER,
    source        TEXT NOT NULL,
    verification  TEXT NOT NULL DEFAULT 'unverified' CHECK (verification IN ('confirmed','reported','unverified')),
    updated_at    INTEGER NOT NULL
);

-- ── Ingestion (raw, append-only) ───────────────────────────────────────────
CREATE TABLE IF NOT EXISTS ingest_batch (
    batch_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    source        TEXT NOT NULL,                  -- blizzard_api|ahfyi|addon|csv|json|manual
    content_sha256 TEXT NOT NULL UNIQUE,          -- batch-level dedup
    market_id     TEXT REFERENCES market(market_id),
    observed_at   INTEGER NOT NULL,               -- snapshot time
    ingested_at   INTEGER NOT NULL,
    complete      INTEGER NOT NULL DEFAULT 1,     -- 0 = partial scan
    scope         TEXT NOT NULL DEFAULT 'all',    -- all|items|commodities|item-list: what the batch claims to cover
    rows_accepted INTEGER NOT NULL DEFAULT 0,
    rows_rejected INTEGER NOT NULL DEFAULT 0,
    rows_duplicate INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL CHECK (status IN ('ok','partial','failed')),
    note          TEXT
);

CREATE TABLE IF NOT EXISTS ingest_rejection (
    batch_id   INTEGER NOT NULL REFERENCES ingest_batch(batch_id),
    row_ref    TEXT,
    reason     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS auction_observation (
    obs_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id      INTEGER NOT NULL REFERENCES ingest_batch(batch_id),
    source        TEXT NOT NULL,
    market_id     TEXT NOT NULL REFERENCES market(market_id),
    item_key      TEXT NOT NULL,                  -- "itemId" or "itemId|variant" (variants never flattened)
    item_id       INTEGER NOT NULL,
    item_level    INTEGER,
    auction_ref   TEXT NOT NULL,                  -- source auction id, or entry hash for aggregated rows
    quantity      INTEGER NOT NULL CHECK (quantity > 0),
    unit_buyout   INTEGER CHECK (unit_buyout IS NULL OR unit_buyout > 0),
    stack_buyout  INTEGER,
    bid           INTEGER,                        -- whole stack
    time_left     TEXT,                           -- SHORT|MEDIUM|LONG|VERY_LONG|UNKNOWN
    listing_count INTEGER NOT NULL DEFAULT 1,     -- >1 when source pre-aggregates identical listings
    observed_at   INTEGER NOT NULL,
    confidence    REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1)
    -- A listing is stored once per (source, market_id, auction_ref, observed_at). Enforced by
    -- ux_obs_batch_ref (batch_id, auction_ref), created in repository.migrate, plus write_batch's check
    -- against other batches of the same source, market and time. That index also serves batch lookups.
    -- Databases from before keep UNIQUE(source, market_id, auction_ref, observed_at) and ix_obs_batch
    -- until maintenance rebuilds the table (repository.rebuild_observation_index).
);
CREATE INDEX IF NOT EXISTS ix_obs_item_time ON auction_observation (market_id, item_key, observed_at);

-- ── Derived (rebuildable) ──────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS price_daily (
    market_id     TEXT NOT NULL,
    item_key      TEXT NOT NULL,
    day           INTEGER NOT NULL,               -- UTC epoch day
    min_unit      INTEGER, p10_unit INTEGER, median_unit INTEGER, mean_unit INTEGER, max_unit INTEGER,
    market_value  INTEGER,                        -- floor-weighted, outliers removed
    units_listed  INTEGER NOT NULL,               -- mean units per snapshot that day
    listings      INTEGER NOT NULL,
    snapshots     INTEGER NOT NULL,
    outliers_removed INTEGER NOT NULL,
    sources       TEXT NOT NULL,                  -- comma list
    confidence    REAL NOT NULL,
    computed_at   INTEGER NOT NULL,
    PRIMARY KEY (market_id, item_key, day)
);

CREATE TABLE IF NOT EXISTS data_quality_issue (
    issue_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT NOT NULL,                     -- source_disagreement|stale_market|thin_market|outlier|missing_item
    market_id  TEXT, item_key TEXT, day INTEGER,
    detail     TEXT NOT NULL,
    created_at INTEGER NOT NULL
);

-- ── Game reference data ────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS profession (
    profession_id INTEGER PRIMARY KEY,
    name          TEXT NOT NULL UNIQUE,
    kind          TEXT NOT NULL CHECK (kind IN ('primary_gathering','primary_crafting','secondary')),
    max_skill     INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS recipe (
    recipe_id       INTEGER PRIMARY KEY,          -- spell id
    name            TEXT NOT NULL,
    profession_id   INTEGER NOT NULL REFERENCES profession(profession_id),
    required_skill  INTEGER,
    required_level  INTEGER,
    skill_orange INTEGER, skill_yellow INTEGER, skill_green INTEGER, skill_grey INTEGER,
    learned_from    TEXT,                         -- trainer|vendor|drop|quest|discovery|unknown
    learned_from_ref TEXT,
    specialization  TEXT,
    source          TEXT NOT NULL,
    verification    TEXT NOT NULL DEFAULT 'unverified' CHECK (verification IN ('confirmed','reported','unverified')),
    game_build      TEXT
);

CREATE TABLE IF NOT EXISTS recipe_reagent (
    recipe_id  INTEGER NOT NULL REFERENCES recipe(recipe_id),
    item_id    INTEGER NOT NULL,
    quantity   INTEGER NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (recipe_id, item_id)
);

CREATE TABLE IF NOT EXISTS recipe_output (
    recipe_id    INTEGER NOT NULL REFERENCES recipe(recipe_id),
    item_id      INTEGER NOT NULL,
    qty_min      INTEGER NOT NULL CHECK (qty_min > 0),
    qty_max      INTEGER NOT NULL,
    qty_expected REAL,                            -- NULL = use (min+max)/2, flagged as assumption
    PRIMARY KEY (recipe_id, item_id),
    CHECK (qty_max >= qty_min)
);

CREATE TABLE IF NOT EXISTS vendor (
    npc_id   INTEGER PRIMARY KEY,
    name     TEXT NOT NULL,
    zone     TEXT,
    faction  TEXT,
    source   TEXT NOT NULL,
    verification TEXT NOT NULL DEFAULT 'unverified'
);

CREATE TABLE IF NOT EXISTS vendor_price (
    npc_id      INTEGER NOT NULL REFERENCES vendor(npc_id),
    item_id     INTEGER NOT NULL,
    price       INTEGER NOT NULL CHECK (price >= 0),  -- copper per purchase unit
    unit_qty    INTEGER NOT NULL DEFAULT 1,
    limited     INTEGER NOT NULL DEFAULT 0,
    observed_at INTEGER NOT NULL,
    source      TEXT NOT NULL,
    PRIMARY KEY (npc_id, item_id, observed_at)
);

CREATE TABLE IF NOT EXISTS farm_location (
    location_id INTEGER PRIMARY KEY AUTOINCREMENT,
    zone TEXT NOT NULL, subzone TEXT,
    map_id INTEGER, x REAL, y REAL,               -- NULL unless verified
    level_min INTEGER, level_max INTEGER,
    category TEXT NOT NULL,
    faction_access TEXT,                          -- alliance|horde|both|contested
    difficulty TEXT,
    notes TEXT,
    source TEXT NOT NULL,
    verification TEXT NOT NULL DEFAULT 'unverified'
);

CREATE TABLE IF NOT EXISTS loot_table_entry (
    location_id INTEGER REFERENCES farm_location(location_id),
    npc_id      INTEGER,
    object_id   INTEGER,
    item_id     INTEGER NOT NULL,
    drop_rate   REAL,                             -- NULL = unknown; never guessed
    sample_size INTEGER,
    source      TEXT NOT NULL,
    verification TEXT NOT NULL DEFAULT 'unverified',
    avg_quantity REAL                             -- items per drop; NULL = unknown (Everloot has none)
);
-- One row per (npc or object, item, source): ux_loot_entry ON loot_table_entry (COALESCE(npc_id,-1),
-- COALESCE(object_id,-1), item_id, source), created by numbered migration 18 after removing repeated rows (not
-- here: this script runs before the numbered steps, and the index can't be built while repeats exist).

-- ── User data ──────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS character (
    character_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name   TEXT NOT NULL,
    region TEXT NOT NULL,
    faction TEXT, class TEXT, race TEXT, level INTEGER,
    home_market_id TEXT REFERENCES market(market_id),
    guid   TEXT,                                  -- the game's character GUID (the addon's key), when known
    realm  TEXT NOT NULL DEFAULT '',              -- '' = not recorded (characters imported before realms were kept)
    UNIQUE (name, region, realm)                  -- + ux_character_guid (migration 8)
);

CREATE TABLE IF NOT EXISTS character_profession (
    character_id INTEGER NOT NULL REFERENCES character(character_id),
    profession_id INTEGER NOT NULL REFERENCES profession(profession_id),
    skill INTEGER NOT NULL, max_skill INTEGER NOT NULL,
    observed_at INTEGER NOT NULL,
    PRIMARY KEY (character_id, profession_id)
);

CREATE TABLE IF NOT EXISTS character_recipe (
    character_id INTEGER NOT NULL REFERENCES character(character_id),
    recipe_id INTEGER NOT NULL,
    observed_at INTEGER NOT NULL,
    PRIMARY KEY (character_id, recipe_id)
);

CREATE TABLE IF NOT EXISTS farming_session (
    session_id INTEGER PRIMARY KEY AUTOINCREMENT,
    character_id INTEGER REFERENCES character(character_id),
    location_id INTEGER REFERENCES farm_location(location_id),
    started_at INTEGER NOT NULL, ended_at INTEGER,
    start_money INTEGER, end_money INTEGER,
    consumables_cost INTEGER NOT NULL DEFAULT 0,
    zone TEXT,
    notes TEXT,
    external_ref TEXT UNIQUE,                     -- addon session id; makes re-import idempotent
    source TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS farming_session_item (
    session_id INTEGER NOT NULL REFERENCES farming_session(session_id),
    item_id INTEGER NOT NULL,
    quantity INTEGER NOT NULL,
    PRIMARY KEY (session_id, item_id)
);


CREATE TABLE IF NOT EXISTS gold_transaction (
    tx_id INTEGER PRIMARY KEY AUTOINCREMENT,
    character_id INTEGER REFERENCES character(character_id),
    occurred_at INTEGER NOT NULL,
    amount INTEGER NOT NULL,                      -- signed copper
    category TEXT NOT NULL,
    item_id INTEGER, quantity INTEGER,
    source TEXT NOT NULL, source_ref TEXT,
    confidence REAL NOT NULL,
    fingerprint TEXT NOT NULL,
    duplicate_of INTEGER REFERENCES gold_transaction(tx_id),
    batch_id INTEGER REFERENCES ingest_batch(batch_id),
    UNIQUE (source, source_ref)
);
CREATE INDEX IF NOT EXISTS ix_tx_fp ON gold_transaction (fingerprint);


CREATE TABLE IF NOT EXISTS watchlist (
    market_id TEXT NOT NULL, item_key TEXT NOT NULL,
    alert_below INTEGER, alert_above INTEGER,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (market_id, item_key)
);

-- ── v2: addon-derived and app tables ───────────────────────────────────────
CREATE TABLE IF NOT EXISTS inventory_snapshot (
    character_id INTEGER NOT NULL REFERENCES character(character_id),
    location     TEXT NOT NULL CHECK (location IN ('bags','bank','reagentbank','mail','auctions')),
    item_id      INTEGER NOT NULL,
    quantity     INTEGER NOT NULL CHECK (quantity > 0),
    observed_at  INTEGER NOT NULL,
    PRIMARY KEY (character_id, location, item_id, observed_at)
);


CREATE TABLE IF NOT EXISTS addon_diagnostic (
    character_id INTEGER REFERENCES character(character_id),
    check_name   TEXT NOT NULL,
    ok           INTEGER NOT NULL,
    detail       TEXT,
    client_build TEXT,
    observed_at  INTEGER NOT NULL,
    PRIMARY KEY (character_id, check_name)
);

CREATE TABLE IF NOT EXISTS price_alert (
    alert_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    market_id  TEXT NOT NULL,
    item_key   TEXT NOT NULL,
    -- below/above: copper; pct_under_median: percent under the 30-day median; supply_below: units listed
    direction  TEXT NOT NULL CHECK (direction IN ('below','above','pct_under_median','supply_below')),
    threshold  INTEGER NOT NULL CHECK (threshold > 0),
    active     INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL,
    last_triggered_at INTEGER,
    last_value INTEGER
);

CREATE TABLE IF NOT EXISTS portfolio_position (
    position_id INTEGER PRIMARY KEY AUTOINCREMENT,
    character_id INTEGER REFERENCES character(character_id),
    market_id   TEXT NOT NULL,
    item_key    TEXT NOT NULL,
    quantity    INTEGER NOT NULL CHECK (quantity > 0),
    unit_cost   INTEGER NOT NULL CHECK (unit_cost >= 0),
    acquired_at INTEGER NOT NULL,
    status      TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','sold','written_off')),
    closed_at   INTEGER,
    unit_sale   INTEGER,
    source      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_setting (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS advisor_message (
    msg_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL,
    role       TEXT NOT NULL CHECK (role IN ('user','assistant','tool')),
    content    TEXT NOT NULL,
    tool_json  TEXT,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_advisor_conv ON advisor_message (conversation_id, msg_id);

CREATE TABLE IF NOT EXISTS world_position (
    kind       TEXT NOT NULL CHECK (kind IN ('npc','object','node')),
    ref_id     INTEGER NOT NULL,
    name       TEXT,
    map_id     INTEGER NOT NULL,
    x          REAL NOT NULL CHECK (x BETWEEN 0 AND 100),
    y          REAL NOT NULL CHECK (y BETWEEN 0 AND 100),
    level      INTEGER,
    source     TEXT NOT NULL,
    captured_at INTEGER NOT NULL,
    PRIMARY KEY (kind, ref_id, map_id, x, y, source)
);
CREATE INDEX IF NOT EXISTS ix_world_map ON world_position (map_id, kind);

CREATE TABLE IF NOT EXISTS gold_snapshot (
    character_id INTEGER NOT NULL REFERENCES character(character_id),
    observed_at  INTEGER NOT NULL,
    copper       INTEGER NOT NULL CHECK (copper >= 0),
    source       TEXT NOT NULL,
    PRIMARY KEY (character_id, observed_at)
);

CREATE TABLE IF NOT EXISTS recipe_difficulty_obs (
    character_id INTEGER NOT NULL REFERENCES character(character_id),
    recipe_id    INTEGER NOT NULL,
    skill        INTEGER NOT NULL,                -- character skill when observed
    difficulty   INTEGER NOT NULL,                -- 0 orange(optimal) 1 yellow 2 green 3 grey (Enum.TradeskillRelativeDifficulty)
    observed_at  INTEGER NOT NULL,
    PRIMARY KEY (character_id, recipe_id, skill)
);

-- ── v3: third-party daily history (kept apart from raw scans; own data wins per day) ──
CREATE TABLE IF NOT EXISTS external_daily (
    source     TEXT NOT NULL,                     -- ahfyi
    market_id  TEXT NOT NULL,
    item_key   TEXT NOT NULL,
    day        INTEGER NOT NULL,                  -- UTC epoch day
    low        INTEGER,                           -- semantics per source docs (ahfyi: undocumented)
    last       INTEGER,
    quantity   INTEGER,
    fetched_at INTEGER NOT NULL,
    PRIMARY KEY (source, market_id, item_key, day)
);

-- Pooled auction sales of other Gold Intel users who share theirs (sources/shared_sales.py): per house,
-- item and UTC day, published by the collector only when 2+ installs sold it. units = what they sold
-- together (a floor of the market's sales), median/low/high = of each seller's own average price.
CREATE TABLE IF NOT EXISTS community_sales (
    market_id    TEXT NOT NULL,
    item_key     TEXT NOT NULL,
    day          INTEGER NOT NULL,
    contributors INTEGER NOT NULL,
    units        INTEGER NOT NULL,
    median_unit  INTEGER NOT NULL,
    low_unit     INTEGER NOT NULL,
    high_unit    INTEGER NOT NULL,
    fetched_at   INTEGER NOT NULL,
    PRIMARY KEY (market_id, item_key, day)
);

-- Pooled gap scans (sources/shared_sales.py): per house and item, the lowest prices other players' addon scans
-- saw between Blizzard's hourly updates, from the collector. One row per item: the house's rows are replaced
-- at every download. Prices in copper; observed_at in ms; blizzard_at = the snapshot the gap follows.
CREATE TABLE IF NOT EXISTS community_scan (
    market_id    TEXT NOT NULL,
    item_key     TEXT NOT NULL,
    observed_at  INTEGER NOT NULL,
    contributors INTEGER NOT NULL,
    median_unit  INTEGER NOT NULL,
    low_unit     INTEGER NOT NULL,
    high_unit    INTEGER NOT NULL,
    units        INTEGER NOT NULL,
    blizzard_at  INTEGER NOT NULL,
    fetched_at   INTEGER NOT NULL,
    PRIMARY KEY (market_id, item_key)
);

-- The Opportunities board's last build per house (services/opportunities.py): served at once after a restart
-- while the cache warmer rebuilds it, and read by the in-game data file. data_key = what it was built from.
CREATE TABLE IF NOT EXISTS opportunity_snapshot (
    market_id TEXT PRIMARY KEY,
    built_at  INTEGER NOT NULL,
    data_key  TEXT,
    body      TEXT NOT NULL
);

-- Predicted against actual (services/track_record.py): a cart line's expected profit per unit, recorded when it
-- was added; outcomes come from purchase and sale mail.
CREATE TABLE IF NOT EXISTS trade_prediction (
    k           TEXT NOT NULL,
    created_at  INTEGER NOT NULL,
    strategy    TEXT NOT NULL,
    item_id     INTEGER NOT NULL,
    buy_house   TEXT,
    sell_house  TEXT,
    qty         INTEGER NOT NULL,
    buy_price   INTEGER,
    sell_unit   INTEGER,
    profit_unit INTEGER NOT NULL,
    basis       TEXT,
    PRIMARY KEY (k, created_at)
);

CREATE TABLE IF NOT EXISTS external_fetch (
    source     TEXT NOT NULL,
    market_id  TEXT NOT NULL,
    item_key   TEXT NOT NULL,
    fetched_at INTEGER NOT NULL,
    status     TEXT NOT NULL,                     -- ok | no_data | error
    PRIMARY KEY (source, market_id, item_key)
);

-- Map extents in world coordinates (yards) reported by Everloot installs (map_bounds records);
-- used to turn 0-100 map coordinates into yards for route lengths.
CREATE TABLE IF NOT EXISTS map_bounds (
    map_id      INTEGER PRIMARY KEY,
    continent_id INTEGER,
    left_       REAL NOT NULL, top_ REAL NOT NULL, right_ REAL NOT NULL, bottom_ REAL NOT NULL,
    source      TEXT NOT NULL,
    captured_at INTEGER NOT NULL
);

-- Map names seen in-game by the addon (C_Map.GetMapInfo).
CREATE TABLE IF NOT EXISTS map_name (
    map_id   INTEGER PRIMARY KEY,
    name     TEXT NOT NULL,
    source   TEXT NOT NULL
);

-- ── Gold guides ────────────────────────────────────────────────────────────
-- Creators and channels followed for gold guides (YouTube channel RSS, websites).
CREATE TABLE IF NOT EXISTS guide_source (
    source_key  TEXT PRIMARY KEY,
    platform    TEXT NOT NULL CHECK (platform IN ('youtube','web')),
    name        TEXT NOT NULL,
    url         TEXT,                         -- channel or site URL, or a video used to find the channel
    channel_id  TEXT,                         -- YouTube UC... id once resolved
    follow      INTEGER NOT NULL DEFAULT 1,
    origin      TEXT NOT NULL,                -- curated | user | discovered
    last_checked_at INTEGER,
    last_error  TEXT
);

-- Guides: curated summaries (our own words), feed items from followed channels, user-added links.
CREATE TABLE IF NOT EXISTS guide (
    guide_id    TEXT PRIMARY KEY,             -- 'yt:<videoId>' or 'web:<slug>'
    source_key  TEXT REFERENCES guide_source(source_key),
    kind        TEXT NOT NULL,                -- video | article | news
    title       TEXT NOT NULL,
    url         TEXT NOT NULL,
    published_at INTEGER,
    category    TEXT,                         -- farming | dungeon | gathering | crafting | flipping | auction_house | vendor_flip | strategy | warning | ...
    level_min   INTEGER, level_max INTEGER,
    status      TEXT NOT NULL DEFAULT 'unreviewed',  -- active | caution | exploit_banned | nerfed | unreviewed
    claimed_gph INTEGER,                      -- copper/hour as CLAIMED by the creator; never treated as verified
    claim_note  TEXT,
    summary     TEXT,                         -- our paraphrase (curated) or a short excerpt of the description (feed)
    how_to_check TEXT,
    details_json TEXT,                        -- items, zones, classes, links, check
    origin      TEXT NOT NULL,                -- curated | feed | user
    added_at    INTEGER NOT NULL,
    user_state  TEXT NOT NULL DEFAULT 'new',  -- new | saved | tried | hidden
    user_notes  TEXT,
    user_gph    INTEGER                       -- what it actually made for you (copper/hour)
);
CREATE INDEX IF NOT EXISTS ix_guide_pub ON guide (published_at);

-- ── Disenchanting (Everloot /api/rollups/disenchant, CC BY-SA 4.0) ─────────
-- Bands sort items by class, quality and item level (from the game files); materials are
-- player-reported averages per disenchant.
CREATE TABLE IF NOT EXISTS disenchant_band (
    band_id    TEXT PRIMARY KEY,
    item_class INTEGER, quality INTEGER, min_level INTEGER, max_level INTEGER,
    label      TEXT,
    windows    INTEGER,                        -- disenchants observed in this band
    source     TEXT NOT NULL,
    fetched_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS disenchant_material (
    band_id    TEXT NOT NULL REFERENCES disenchant_band(band_id),
    item_id    INTEGER NOT NULL,
    chance     REAL,                           -- chance per disenchant
    per_disenchant REAL,                       -- mean units per disenchant
    PRIMARY KEY (band_id, item_id)
);

-- Deal alerts: each deal is announced once (alert_key dedupes); seen = opened in the dashboard.
CREATE TABLE IF NOT EXISTS deal_alert (
    alert_key   TEXT PRIMARY KEY,               -- kind:market:item[:bucket]
    kind        TEXT NOT NULL,                  -- buy_signal | price_alert | vendor_flip | flip | watch
    market_id   TEXT,
    item_key    TEXT,
    title       TEXT NOT NULL,
    detail      TEXT,
    value       INTEGER,                        -- copper: profit or price, depending on kind
    created_at  INTEGER NOT NULL,
    seen_at     INTEGER,
    notified    TEXT                            -- channels it was sent to: mac,discord
);
CREATE INDEX IF NOT EXISTS ix_deal_alert_time ON deal_alert (created_at);

-- ── Pre-computed demand ────────────────────────────────────────────────────
-- (demand v1's demand_daily / demand_repo_daily, and the never-used crafting_session,
--  market_recommendation and loot_event, are dropped by migration 10: GB-099)
CREATE INDEX IF NOT EXISTS ix_batch_market_src_time ON ingest_batch (market_id, source, scope, observed_at);

-- ── Auction mail read by the addon (Mail.lua): sales, purchases, expired/cancelled ─────────────
CREATE TABLE IF NOT EXISTS auction_mail (
    mail_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    character_id INTEGER NOT NULL REFERENCES character(character_id),
    kind         TEXT NOT NULL CHECK (kind IN ('sale','purchase','expired','cancelled')),
    occurred_at  INTEGER NOT NULL,               -- when the mail arrived (from days left, +-1 min)
    market_id    TEXT,                           -- from the sender: Horde/Alliance/Neutral auction house
    item_id      INTEGER,
    item_name    TEXT,
    quantity     INTEGER NOT NULL,
    gross        INTEGER,                        -- sale price / price paid (copper, whole auction)
    cut          INTEGER,                        -- AH cut taken from a sale
    deposit      INTEGER,
    net          INTEGER,                        -- money attached to the sale mail
    counterparty TEXT,
    fingerprint  TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS ix_mail_item ON auction_mail (item_id, kind, occurred_at);
-- one house's sales/purchases over a time window (sale deposits, recent sale prices, scorecards). Migration 17.
CREATE INDEX IF NOT EXISTS ix_mail_market_time ON auction_mail (market_id, kind, occurred_at);

-- Content events (raid unlocks, patches): dates you can plan stockpiles around (events.py).
CREATE TABLE IF NOT EXISTS content_event (
    event_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    key        TEXT UNIQUE,                     -- set for built-in events, so they're added once
    name       TEXT NOT NULL,
    day        INTEGER NOT NULL,                -- UTC epoch day it starts
    categories TEXT NOT NULL,                   -- comma list of events.CATEGORIES keys
    note       TEXT,
    source     TEXT,                            -- where the date comes from
    created_at INTEGER NOT NULL
);

-- Crafts you made (addon: successful casts of your recipes; Create All batches kept together).
CREATE TABLE IF NOT EXISTS craft_log (
    character_id INTEGER NOT NULL REFERENCES character(character_id),
    recipe_id    INTEGER NOT NULL,
    crafts       INTEGER NOT NULL,
    occurred_at  INTEGER NOT NULL,
    fingerprint  TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS ix_craft_log_time ON craft_log (occurred_at);

-- Items quests ask for (QuestieDB's Forever quest data, downloaded weekly; replaced on each sync).
CREATE TABLE IF NOT EXISTS quest_item (
    item_id        INTEGER NOT NULL,
    quest_id       INTEGER NOT NULL,
    name           TEXT,
    quest_level    INTEGER,
    min_level      INTEGER,
    side           TEXT NOT NULL,           -- alliance | horde | both
    repeatable     INTEGER NOT NULL DEFAULT 0,
    objective_text TEXT,
    PRIMARY KEY (item_id, quest_id)
);

-- Coins mobs drop: your own loot (cumulative totals from the addon; replaced on each import).
-- copper / kills = average coin a kill. kills counts every corpse you looted, coins or not.
CREATE TABLE IF NOT EXISTS npc_coin (
    npc_id      INTEGER NOT NULL,
    kills       INTEGER NOT NULL,
    copper      INTEGER NOT NULL,
    source      TEXT NOT NULL,
    PRIMARY KEY (npc_id, source)
);

-- Your own drop totals per WoW account (the addon's cumulative GoldIntelDB.drops). Only a newer save of
-- the same account replaces them; npc_coin and loot_table_entry ('addon:your-loot') are the sums over
-- accounts, so a second account or an older file never overwrites the first (GI-032).
CREATE TABLE IF NOT EXISTS addon_drop_total (
    account_key TEXT NOT NULL,                 -- GoldIntelDB.accountKey ('' for saves without one)
    kind        TEXT NOT NULL CHECK (kind IN ('npc','object')),
    ref_id      INTEGER NOT NULL,
    looted      INTEGER NOT NULL,              -- w: corpses / nodes looted
    coin_kills  INTEGER,                       -- cw: kills counted for coins
    copper      INTEGER,                       -- c: copper looted from them
    items       TEXT NOT NULL,                 -- JSON {item_id: [times dropped, total quantity]}
    saved_at    INTEGER NOT NULL,              -- the save (ms) these totals are from
    PRIMARY KEY (account_key, kind, ref_id)
);

-- Mob levels you saw in game (the addon notes them on target/mouseover); trusted over reported ones.
CREATE TABLE IF NOT EXISTS npc_level (
    npc_id      INTEGER PRIMARY KEY,
    name        TEXT,
    level_min   INTEGER NOT NULL,
    level_max   INTEGER NOT NULL,
    observed_at INTEGER NOT NULL,
    source      TEXT NOT NULL
);

-- Every profession recipe in the WoW: Forever client (from the data repo's recipes.json.gz): the
-- profession planner's source, so it works for professions and recipes a character doesn't have.
CREATE TABLE IF NOT EXISTS recipe_catalog (
    recipe_id     INTEGER PRIMARY KEY,           -- spell id
    name          TEXT NOT NULL,
    profession    TEXT NOT NULL,
    skill_line    INTEGER NOT NULL,
    reagents      TEXT NOT NULL,                 -- JSON [[item_id, qty], ...]
    makes_item    INTEGER,
    makes_qty     REAL,
    orange        INTEGER,                       -- NULL = not in the client data
    orange_source TEXT,
    yellow        INTEGER NOT NULL,
    green         INTEGER NOT NULL,
    grey          INTEGER NOT NULL,
    learn         TEXT NOT NULL,                 -- trainer | auto | item
    teach_item    INTEGER,
    teach_skill   INTEGER,
    build         TEXT
);
CREATE INDEX IF NOT EXISTS ix_recipe_catalog_prof ON recipe_catalog (profession);
CREATE TABLE IF NOT EXISTS catalog_item (
    item_id  INTEGER PRIMARY KEY,
    name     TEXT,
    buy      INTEGER,                            -- the client's vendor buy price (if a vendor sells it)
    sell     INTEGER                             -- vendor sell price
);
-- What profession trainers offer, seen by the addon when you open a trainer: the skill each recipe
-- needs and its cost (the client tables don't have these for trainer recipes).
CREATE TABLE IF NOT EXISTS trainer_service (
    profession  TEXT NOT NULL,
    name        TEXT NOT NULL,
    req_skill   INTEGER,
    cost        INTEGER,
    req_level   INTEGER,
    observed_at INTEGER NOT NULL,
    PRIMARY KEY (profession, name)
);

-- Demand v2 (market/lifecycle.py): per item and day, what the paired snapshots say was bought,
-- cancelled or possibly expired. source = 'own' (this computer's Blizzard snapshots) or 'repo'
-- (the shared data). Columns follow lifecycle.FIELDS.
CREATE TABLE IF NOT EXISTS demand2_daily (
    market_id   TEXT NOT NULL,
    item_key    TEXT NOT NULL,
    day         INTEGER NOT NULL,
    source      TEXT NOT NULL,
    sales_est   REAL NOT NULL,
    sales_lo    INTEGER NOT NULL,
    sales_hi    INTEGER NOT NULL,
    partial     INTEGER NOT NULL,
    early       INTEGER NOT NULL,
    cancels     INTEGER NOT NULL,
    ambiguous   INTEGER NOT NULL,
    events      INTEGER NOT NULL,
    span_ms     INTEGER NOT NULL,
    pairs       INTEGER NOT NULL,
    rough_pairs INTEGER NOT NULL,
    max_gap_ms  INTEGER NOT NULL,
    sold_value  INTEGER NOT NULL,
    PRIMARY KEY (market_id, item_key, day, source)
) WITHOUT ROWID;

-- "this house's prices for the last N days" (screens, rollup checks, history pages): without it every
-- day of the market was scanned
CREATE INDEX IF NOT EXISTS ix_price_daily_market_day ON price_daily (market_id, day);

-- ledger: cross-source dedupe and transfer pairing look up by amount and time (they scanned the table)
CREATE INDEX IF NOT EXISTS ix_tx_amount_time ON gold_transaction (amount, occurred_at);
CREATE INDEX IF NOT EXISTS ix_tx_time ON gold_transaction (occurred_at, character_id);
CREATE INDEX IF NOT EXISTS ix_gold_snapshot_time ON gold_snapshot (observed_at, character_id);

-- Things you bought or crafted that left without being sold on the AH (used, disenchanted, given
-- away, vendored...): the Flip/Craft Tracker takes them off your open positions, oldest first.
CREATE TABLE IF NOT EXISTS tracker_removal (
    removal_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tracker    TEXT NOT NULL CHECK (tracker IN ('flip','craft')),
    item_id    INTEGER NOT NULL,
    quantity   INTEGER NOT NULL CHECK (quantity > 0),
    reason     TEXT NOT NULL,                 -- used | disenchanted | vendored | gifted | lost | other
    value      INTEGER,                       -- what you got back (copper), if anything
    note       TEXT,
    created_at INTEGER NOT NULL
);

-- Your auctions as the addon last saw them at each house (My Auctions page): replaced per character
-- and house on every import.
CREATE TABLE IF NOT EXISTS own_auction (
    character_id INTEGER NOT NULL REFERENCES character(character_id),
    house        TEXT NOT NULL,                -- 'n' neutral | 'f' the character's faction house
    market_id    TEXT,
    auction_id   INTEGER,
    item_id      INTEGER NOT NULL,
    quantity     INTEGER NOT NULL,
    buyout       INTEGER NOT NULL,             -- whole auction, copper
    status       INTEGER NOT NULL,             -- 0 active, 1 sold (money waiting in the mailbox)
    time_left_s  INTEGER,
    seen_at      INTEGER NOT NULL,
    unit_price   INTEGER                       -- per unit, as the addon read it (NULL: older addon; buyout / quantity)
);
CREATE INDEX IF NOT EXISTS ix_own_auction_char ON own_auction (character_id, house);

-- ── Demand calibration (market/calibration.py) ──────────────────────────────────────────────────
-- Every auction of yours the addon has listed (with its auction id), kept after it leaves the
-- My Auctions list, with its outcome from your mail and what the Blizzard snapshots saw of it.
CREATE TABLE IF NOT EXISTS own_auction_track (
    auction_id      INTEGER PRIMARY KEY,
    character_id    INTEGER NOT NULL,
    house           TEXT NOT NULL,
    market_id       TEXT,
    item_id         INTEGER NOT NULL,
    quantity        INTEGER NOT NULL,
    buyout          INTEGER NOT NULL,
    first_seen      INTEGER NOT NULL,          -- first addon save listing it
    last_seen       INTEGER NOT NULL,          -- last addon save listing it
    last_active     INTEGER,                   -- last save listing it as still for sale
    time_left_s     INTEGER,                   -- at last_active
    first_time_left_s INTEGER,                 -- at first_seen
    seen_sold       INTEGER NOT NULL DEFAULT 0,-- the addon saw it as sold (money in the mailbox)
    gone_at         INTEGER,                   -- first save of that house that no longer listed it
    outcome         TEXT,                      -- sold | expired | cancelled (NULL: not known yet)
    outcome_source  TEXT,                      -- mail | addon
    outcome_at      INTEGER,
    mail_id         INTEGER UNIQUE,            -- the auction_mail row it was matched to
    snap_market     TEXT,                      -- the Blizzard snapshot evidence (bz:<auction_id>)
    snap_scope      TEXT,
    snap_seen       INTEGER,                   -- snapshots it was in
    snap_last_at    INTEGER,                   -- last snapshot with it
    snap_time_left  TEXT,                      -- its time-left bucket there
    snap_unit       INTEGER,
    snap_floor      INTEGER,                   -- cheapest unit of the item in that snapshot
    snap_gone_at    INTEGER,                   -- next complete snapshot without it
    snap_class      TEXT,                      -- what the classifier made of it: early_near | early_high | cancel_proven | ambiguous | partial | too_far
    updated_at      INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_own_track_item ON own_auction_track (market_id, item_id);

-- Classifier weights measured on your own auctions (scope 'all'; band early_near | early_high), with
-- the samples behind them. `used` = 1 when there were enough samples to replace the default.
CREATE TABLE IF NOT EXISTS demand_calibration (
    scope      TEXT NOT NULL,
    band       TEXT NOT NULL,
    w          REAL,                           -- fitted (shrunk toward the default)
    w_default  REAL NOT NULL,
    n          INTEGER NOT NULL,               -- auctions with a known outcome in this band
    sold       INTEGER NOT NULL,
    cancelled  INTEGER NOT NULL,
    expired    INTEGER NOT NULL,               -- should be 0: the classifier said it couldn't have expired
    lo80       REAL, hi80 REAL,
    used       INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (scope, band)
);

-- Your share of a house's estimated sales of an item while you had it listed (replaces the flat 25%
-- once there are enough samples; see calibration.MIN_SHARE_*).
CREATE TABLE IF NOT EXISTS demand_share (
    market_id    TEXT NOT NULL,
    item_key     TEXT NOT NULL,
    share        REAL,                         -- measured (clamped), NULL if no estimate to compare with
    used         INTEGER NOT NULL,
    auctions     INTEGER NOT NULL,             -- your auctions with a known outcome
    sold_units   INTEGER NOT NULL,
    listed_h     REAL NOT NULL,                -- hours you had it listed (union of your auctions)
    est_per_day  REAL,                         -- the demand estimate it was compared with
    over         INTEGER NOT NULL DEFAULT 0,   -- you sold more than the estimate says sold in total
    updated_at   INTEGER NOT NULL,
    PRIMARY KEY (market_id, item_key)
) WITHOUT ROWID;

-- Supply flow (market/flow.py): per item and day, from consecutive complete Blizzard snapshots of a
-- house and scope, what was newly posted (auction ids not in the previous snapshot) and what left
-- (gone, or bought out of a stack). Paired with demand2_daily for how much of what left was sold.
CREATE TABLE IF NOT EXISTS supply_flow_daily (
    market_id      TEXT NOT NULL,
    item_key       TEXT NOT NULL,
    day            INTEGER NOT NULL,
    new_units      INTEGER NOT NULL,
    new_auctions   INTEGER NOT NULL,
    new_low_units  INTEGER NOT NULL,          -- new units priced at or below the previous snapshot's floor
    gone_units     INTEGER NOT NULL,          -- whole auctions gone (sold, cancelled or expired)
    partial_units  INTEGER NOT NULL,          -- bought out of a stack still listed
    listed_before  INTEGER NOT NULL,          -- units listed at the earlier snapshot of each pair (summed)
    listed_after   INTEGER NOT NULL,
    first_listed   INTEGER NOT NULL,          -- units listed at the day's first paired snapshot
    last_listed    INTEGER NOT NULL,          -- ... and at its latest snapshot
    pairs          INTEGER NOT NULL,
    span_ms        INTEGER NOT NULL,
    PRIMARY KEY (market_id, item_key, day)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS supply_flow_batch (
    batch_id  INTEGER PRIMARY KEY,            -- the later snapshot of a pair, processed once
    prev      INTEGER NOT NULL                -- the snapshot it was paired with, -1 = none
);

-- Your sale / expiry / cancellation mail from before your auctions carried ids, matched to the
-- Blizzard snapshot listing it most likely was (market/history_match.py). Kept apart from the exact
-- id matches in own_auction_track; only unambiguous matches (status 'matched') are used.
CREATE TABLE IF NOT EXISTS own_auction_hist_match (
    mail_id        INTEGER PRIMARY KEY,        -- auction_mail row
    character_id   INTEGER NOT NULL,
    market_id      TEXT NOT NULL,
    item_id        INTEGER NOT NULL,
    quantity       INTEGER NOT NULL,
    outcome        TEXT NOT NULL,              -- sold | expired | cancelled (from the mail)
    outcome_at     INTEGER NOT NULL,           -- mail time
    status         TEXT NOT NULL,              -- matched | ambiguous | no_match | no_evidence | pending
    candidates     INTEGER NOT NULL DEFAULT 0, -- listings that fit the mail
    confidence     TEXT,                       -- high (price matched) | medium (item, size, time only)
    auction_ref    TEXT,                       -- bz:<auction id> of the matched listing
    snap_scope     TEXT,
    snap_seen      INTEGER,
    snap_first_at  INTEGER,
    snap_last_at   INTEGER,
    snap_time_left TEXT,
    snap_unit      INTEGER,
    snap_floor     INTEGER,
    snap_gone_at   INTEGER,
    snap_class     TEXT,                       -- same verdicts as own_auction_track.snap_class
    updated_at     INTEGER NOT NULL
);

-- Hour of day (market/hours.py): per house, UTC day and item, 24 hourly slots from complete Blizzard
-- snapshots, filled once per snapshot at import (raw snapshots are kept only a few days). Blobs of 24
-- little-endian values; 0 = no snapshot that hour. Only items with 5+ units over 3+ listings in a snapshot.
CREATE TABLE IF NOT EXISTS price_hourly (
    market_id TEXT NOT NULL,
    day       INTEGER NOT NULL,               -- UTC epoch day
    item_key  TEXT NOT NULL,
    mv        BLOB NOT NULL,                  -- 24 x uint32: market value (copper) per UTC hour
    units     BLOB NOT NULL,                  -- 24 x uint16: units listed (saturates at 65535)
    snaps     BLOB NOT NULL,                  -- 24 x uint8: snapshots averaged into the slot
    sales     BLOB,                           -- 24 x float32: estimated units sold (snapshot pairs <= 2 h apart)
    cover     BLOB,                           -- 24 x uint16: minutes of the hour those pairs covered
    PRIMARY KEY (market_id, day, item_key)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS price_hourly_batch (
    batch_id INTEGER PRIMARY KEY,             -- folded into price_hourly once
    sales    INTEGER NOT NULL DEFAULT 0       -- 1 = its pair's sales spread over the hours (or nothing to add)
);

-- "Upgrades for you" (gear/upgrades.py): what each character wears, per equipment slot (1-19), as the
-- addon saw it (GetInventoryItemLink). Replaced per character on every import with newer data.
CREATE TABLE IF NOT EXISTS character_gear (
    character_id INTEGER NOT NULL REFERENCES character(character_id),
    slot         INTEGER NOT NULL,               -- inventory slot: 1 head ... 16 main hand, 17 off hand, 18 ranged
    item_id      INTEGER NOT NULL,
    link         TEXT,                           -- the full item link (enchant, random suffix, bonus ids)
    enchant_id   INTEGER,
    suffix_id    INTEGER,                        -- random suffix / property id from the link, NULL = none
    bonus_ids    TEXT,                           -- JSON [ids] from the link, NULL = none
    stats        TEXT,                           -- JSON {ITEM_MOD_..._SHORT: n} from GetItemStats(link), NULL = not reported
    observed_at  INTEGER NOT NULL,
    PRIMARY KEY (character_id, slot)
);
-- Item stats the game itself reported (addon Gear.lua: GetItemStats for every weapon/armour link seen in
-- AH scans, bags, bank and gear), per variant. Fills the items Forever's client files lack and the
-- random-suffix variants they can't give stats for. item_string = "<itemID>:<suffix>:<bonus ids>"
-- (suffix: the link's random suffix id, a negative one with ".<scaling factor>"; bonus ids sorted, "."-joined).
CREATE TABLE IF NOT EXISTS item_link_stats (
    item_string  TEXT PRIMARY KEY,
    item_id      INTEGER NOT NULL,
    suffix_id    INTEGER,                        -- NULL = none
    bonus_ids    TEXT,                           -- JSON [ids] (sorted), NULL = none
    stats        TEXT,                           -- JSON {ITEM_MOD_..._SHORT: n} as GetItemStats returned it ({} = none)
    armor        INTEGER,                        -- NULL = not reported
    dmg_min      REAL,
    dmg_max      REAL,
    speed        REAL,                           -- weapon speed in seconds (tooltip), NULL = not reported
    inv_type     INTEGER,                        -- from the client's equip location, NULL = unknown
    class_id     INTEGER,
    subclass_id  INTEGER,
    req_level    INTEGER,
    quality      INTEGER,
    item_level   INTEGER,
    observed_at  INTEGER NOT NULL                -- when the addon read it
);
CREATE INDEX IF NOT EXISTS idx_item_link_stats_item ON item_link_stats(item_id);
-- Talent points per tree (tab 1-3 in the client's order), for the dominant tree -> spec.
CREATE TABLE IF NOT EXISTS character_talents (
    character_id INTEGER NOT NULL REFERENCES character(character_id),
    tab          INTEGER NOT NULL,
    name         TEXT,                           -- the client's (possibly localised) tree name
    points       INTEGER,                        -- NULL = the client didn't say
    via          TEXT,
    observed_at  INTEGER NOT NULL,
    PRIMARY KEY (character_id, tab)
);
-- Tables created on first use by their module before (GB-094: DDL outside this file changed the schema
-- cookie from read/import paths, so the next process migrated again and took a full backup).
-- flipping/scorecard.py: the rule and tags of each BUY signal announced.
CREATE TABLE IF NOT EXISTS signal_tag (
    alert_key TEXT NOT NULL, created_at INTEGER NOT NULL, rule TEXT NOT NULL, strategy TEXT,
    risk TEXT, liquidity TEXT, provisional INTEGER, confidence REAL,
    PRIMARY KEY (alert_key, created_at)
);
-- market/deposits.py (the hours-keyed layout of before GI-015 is converted by deposits.ensure).
CREATE TABLE IF NOT EXISTS auction_deposit (
    market_id     TEXT NOT NULL,
    item_id       INTEGER NOT NULL,
    quantity      INTEGER NOT NULL,
    duration_code INTEGER NOT NULL,        -- the client's duration code (1/2/3)
    duration_h    INTEGER NOT NULL,        -- hours that code was believed to mean when stored
    deposit       INTEGER NOT NULL,        -- copper for the whole posting
    source        TEXT NOT NULL,           -- paid | post | quote
    observed_at   INTEGER NOT NULL,        -- ms
    PRIMARY KEY (market_id, item_id, quantity, duration_code, source)
);
-- ingest/variants.py: daily prices still to rebuild after listings moved to their canonical variant key
-- (GB-012). Written in the same transaction as the move, removed once rebuilt: an interrupted re-key
-- resumes where it stopped.
CREATE TABLE IF NOT EXISTS rekey_pending (
    market_id TEXT NOT NULL,
    item_key  TEXT NOT NULL,
    day       INTEGER NOT NULL,
    PRIMARY KEY (market_id, item_key, day)
) WITHOUT ROWID;

-- Disenchant Tracker (disenchanting/tracker.py): your disenchants as the addon recorded them (a successful
-- Disenchant cast, the item it targeted when the client told us, and the materials the loot window or the
-- loot messages gave). One row per cast; item_id NULL = the target wasn't known (the materials still count).
-- Added by numbered migration 12.
CREATE TABLE IF NOT EXISTS de_event (
    de_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    character_id INTEGER NOT NULL REFERENCES character(character_id),
    occurred_at  INTEGER NOT NULL,                -- ms, the cast (server time)
    item_id      INTEGER,                         -- the disenchanted item; NULL: unknown
    item_key     TEXT,                            -- with its variant (random suffix), as elsewhere
    quality      INTEGER,
    item_level   INTEGER,
    mats_source  TEXT NOT NULL DEFAULT 'none',    -- loot (the loot window) | chat (loot messages) | none
    complete     INTEGER NOT NULL DEFAULT 1,      -- 0: the game was reloaded before the loot was read
    source       TEXT NOT NULL DEFAULT 'addon',   -- provenance
    imported_at  INTEGER NOT NULL,                -- ms, first stored
    fingerprint  TEXT NOT NULL UNIQUE             -- character | the addon's record key: re-imports update it
);
CREATE INDEX IF NOT EXISTS ix_de_event_time ON de_event (occurred_at);
CREATE TABLE IF NOT EXISTS de_mat (
    de_id    INTEGER NOT NULL REFERENCES de_event(de_id) ON DELETE CASCADE,
    item_id  INTEGER NOT NULL,                    -- the material
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (de_id, item_id)
);

-- ── Tables created from here on are STRICT ─────────────────────────────────
-- SQLite enforces each column's declared type (an INTEGER column refuses '12abc'). schema_text() (db/repository.py)
-- drops the keyword on SQLite before 3.37, where those tables are ordinary ones. tests/test_db_strict.py keeps
-- every new table STRICT (the tables above are listed there by name, as they were).

-- Slow-query log (db/health.py): per statement shape (values replaced by ?), how often it took
-- GOLDINTEL_SLOW_QUERY_MS (200) or more, the total and longest time, when last, and where it ran (JSON
-- {page or job: count}). The costliest 200 shapes of the last 14 days are kept. Migration 17.
CREATE TABLE IF NOT EXISTS db_slow_query (
    sql        TEXT PRIMARY KEY,
    count      INTEGER NOT NULL,
    total_ms   REAL NOT NULL,
    max_ms     REAL NOT NULL,
    last_at    INTEGER NOT NULL,
    where_json TEXT NOT NULL
) STRICT;

-- Blizzard house mapping (sources/house_match.py, sources/house_merge.py; docs/HOUSE_MAPPING.md): the audit trail.
-- One row per evidence observation (kind 'evidence': one of your complete in-game scans compared with one
-- Blizzard house's snapshot taken within the window) and per decision (promote | demote: automatic; confirm |
-- undo: yours; reject: supporting evidence voided by a contradiction). house = the Blizzard alias
-- ('us:house:113'), market_id = your market. Numbers are NULL on decision rows; detail = JSON (the rule's numbers
-- for a decision, what the merge moved). Never rewritten. Migration 19.
CREATE TABLE IF NOT EXISTS house_audit (
    audit_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    at           INTEGER NOT NULL,                -- ms, when recorded
    kind         TEXT NOT NULL CHECK (kind IN ('evidence','promote','demote','confirm','undo','reject')),
    actor        TEXT NOT NULL CHECK (actor IN ('auto','user')),
    rule_version INTEGER NOT NULL,
    house        TEXT NOT NULL,
    market_id    TEXT NOT NULL,
    scan_at      INTEGER,                         -- your scan (ms)
    snapshot_at  INTEGER,                         -- the Blizzard snapshot compared with it
    mine         INTEGER,                         -- listings in your scan
    theirs       INTEGER,                         -- listings in the snapshot
    shared       INTEGER,                         -- listings in both (multiset of item, quantity, unit price)
    overlap      REAL,                            -- shared / the smaller of the two
    rank         INTEGER,                         -- 1 = the best candidate for that scan
    candidates   INTEGER,                         -- houses compared for that scan
    runner_up    TEXT,                            -- the best other house (NULL: none was compared)
    runner_up_overlap REAL,
    margin       REAL,                            -- overlap / runner-up's overlap (NULL without a runner-up)
    own_checked  INTEGER,                         -- your own auctions active at the scan (auction ids)
    own_found    INTEGER,                         -- ... found in this house's snapshot with the same item and price
    own_elsewhere INTEGER,                        -- ... found in another compared house's snapshot
    verdict      TEXT,                            -- support | unopposed | ambiguous | weak | contradict
    detail       TEXT
) STRICT;
CREATE INDEX IF NOT EXISTS ix_house_audit_pair ON house_audit (house, market_id, kind, at);
CREATE UNIQUE INDEX IF NOT EXISTS ux_house_audit_evidence ON house_audit (market_id, house, scan_at) WHERE kind='evidence';

-- Rows a house merge replaced or left out (sources/house_merge.py), kept so the merge can be undone exactly:
-- audit_id = the promote/confirm decision, side = whose row it was, op = what happened to it (moved | dropped:
-- the house's; kept | replaced: your market's), row_json = the whole row (BLOBs as {"__b": hex}). Removed by
-- the undo that restores them. Migration 19.
CREATE TABLE IF NOT EXISTS house_merge_backup (
    backup_id INTEGER PRIMARY KEY AUTOINCREMENT,
    audit_id  INTEGER NOT NULL,
    tbl       TEXT NOT NULL,
    side      TEXT NOT NULL CHECK (side IN ('house','target')),
    op        TEXT NOT NULL CHECK (op IN ('moved','dropped','kept','replaced')),
    row_json  TEXT NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS ix_house_merge_backup_audit ON house_merge_backup (audit_id, tbl);

-- Times of your own actions (timing.py, docs/TIME_MODEL.md): the addon's per-character `acts` (one entry per
-- AH post, AH buy, mail take, AH window opened / closed; whole seconds) and the Craft Tracker's batches (first
-- and last cast). The time model measures seconds per action from the gaps between consecutive actions of one
-- sitting. Several actions of one kind in the same second are one row with n. STRICT.
CREATE TABLE IF NOT EXISTS action_time (
    character_id INTEGER NOT NULL REFERENCES character(character_id),
    action       TEXT NOT NULL,       -- post | buy | mail | ah_open | ah_open_neutral | ah_open_faction | ah_close | craft
    started_at   INTEGER NOT NULL,    -- ms
    ended_at     INTEGER NOT NULL,    -- ms: a craft batch's last cast; = started_at for one action
    n            INTEGER NOT NULL CHECK (n > 0),
    ref          INTEGER,             -- craft: the recipe (spell) id; NULL otherwise
    PRIMARY KEY (character_id, action, started_at)
) STRICT;

-- Third-party AUCTION SALES figures (sources/external_sales.py, docs/EXTERNAL_SALES.md; migration 22), opt-in and
-- off by default. TradeSkillMaster's measured sales (from its users' recorded sales), read from Umbral Market (per
-- Blizzard house: source 'umbral') and from TSM's public region file (source 'tsm'). One row per source, scope,
-- area, item and UTC day of the source's own update (the newest fetch of a day replaces the earlier one).
--   scope  'house' (area = Blizzard house alias 'us:house:113': survives a house mapping merge),
--          'region' (area = 'us' | 'eu'), 'realm' (area = 'us:realm:<slug>', TSM realm file)
--   umbral rows: sold_per_day is TSM's figure for THAT house; sale_rate and avg_sale_copper are TSM REGION values;
--                market_value is Umbral's market value at the house (mkt); historical is NULL (not published).
-- NEVER published: not uploaded to the shared-sales collector, not written to the data repo, not in the addon
-- data file (tests/test_external_sales.py guards it). Copper is integer; a missing figure is NULL, never 0.
CREATE TABLE IF NOT EXISTS external_sales (
    source            TEXT NOT NULL CHECK (source IN ('umbral','tsm')),
    scope             TEXT NOT NULL CHECK (scope IN ('house','region','realm')),
    area              TEXT NOT NULL,
    item_key          TEXT NOT NULL,
    day               INTEGER NOT NULL,          -- UTC epoch day of source_updated_at
    sold_per_day      REAL,                      -- units a day (TSM soldPerDay)
    sale_rate         REAL,                      -- 0..1: share of auctions that sold (TSM saleRate)
    avg_sale_copper   INTEGER,                   -- average sale price per unit, copper
    market_value      INTEGER,                   -- copper per unit
    historical        INTEGER,                   -- copper per unit (TSM historical; NULL for umbral)
    source_updated_at INTEGER NOT NULL,          -- ms: when the source says the figures were computed
    fetched_at        INTEGER NOT NULL,          -- ms: when this app downloaded them
    PRIMARY KEY (source, scope, area, item_key, day)
) STRICT;
CREATE INDEX IF NOT EXISTS ix_external_sales_item ON external_sales (item_key, day);

-- Umbral Market's latest whole-house item list (sources/umbral_market.py; migration 23): every item and variant of
-- one house's newest scan with all the fields Umbral publishes, replaced on each hourly download (latest only: this
-- is not a history). Behind the Umbral Market page. Copper per unit; a missing value is NULL, never 0.
-- sold_per_day / sale_rate / avg_sale are TradeSkillMaster's figures relayed by Umbral (estimates).
-- NEVER published: not uploaded, not written to the data repo or the addon data file.
CREATE TABLE IF NOT EXISTS umbral_item (
    market_id    TEXT NOT NULL,
    item_id      INTEGER NOT NULL,
    bkey         TEXT NOT NULL DEFAULT '',     -- variant keys; both '' for the plain item
    sfx          TEXT NOT NULL DEFAULT '',
    name         TEXT,
    quality      INTEGER,
    cls          TEXT,                          -- item class / subclass as Umbral sends them
    sub          TEXT,
    ilvl         INTEGER,
    req          INTEGER,
    minp         INTEGER,                       -- lowest buyout (observed)
    mkt          INTEGER,                       -- market value: average of the cheapest 15% of units
    med          INTEGER,                       -- median unit price
    qty          INTEGER,                       -- units listed
    n            INTEGER,                       -- auctions
    chg24        REAL,                          -- % change of mkt over 24 h
    sold_per_day REAL,
    sale_rate    REAL,
    avg_sale     INTEGER,
    scanned_at   INTEGER NOT NULL,              -- ms: Umbral's scan time of the house
    fetched_at   INTEGER NOT NULL,
    PRIMARY KEY (market_id, item_id, bkey, sfx)
) STRICT;

-- ── Forever AH (sources/forever_ah.py): a second auction source, opt-in, never republished ──────────────────
-- The latest whole-house market list from Forever AH's /v1/houses/{key}/market (one row per item, per house).
CREATE TABLE IF NOT EXISTS foreverah_item (
    market_id        TEXT NOT NULL,
    item_id          INTEGER NOT NULL,
    name             TEXT,
    quality          INTEGER,                    -- 0 Poor .. 5 Legendary (Forever AH sends the name; mapped)
    cls              TEXT,
    sub              TEXT,
    ilvl             INTEGER,
    req              INTEGER,
    vendor_sell      INTEGER,                    -- what a vendor pays for one unit (Blizzard item data)
    min_unit         INTEGER,                    -- observed: lowest unit buyout in Forever AH's latest snapshot
    p10_unit         INTEGER,                    -- observed: 10th-percentile unit price of the snapshot
    median_unit      INTEGER,                    -- observed: median unit price of the snapshot
    mean_unit        INTEGER,
    quantity         INTEGER,                    -- observed: units listed
    listings         INTEGER,                    -- observed: auctions
    prev_median_unit INTEGER,                    -- the median change_window_hours ago
    median_chg       REAL,                       -- % change of the median over that window
    min_chg          REAL,
    market_value     INTEGER,                    -- Forever AH's estimate: 14-day weighted average of daily p10
    historical_value INTEGER,                    -- Forever AH's estimate: 60-day value
    trend_pct        REAL,
    days_seen        INTEGER,
    sold_per_day     REAL,                       -- Forever AH's estimate: auctions gone between snapshots (cancels too)
    snapshot_at      INTEGER NOT NULL,           -- ms: Forever AH's snapshot of the house (its as_of)
    fetched_at       INTEGER NOT NULL,
    PRIMARY KEY (market_id, item_id)
) STRICT;

-- Forever AH's deals: single auctions under market value (mode market) or vendor price (mode vendor), latest set.
CREATE TABLE IF NOT EXISTS foreverah_deal (
    market_id     TEXT NOT NULL,
    mode          TEXT NOT NULL CHECK (mode IN ('market','vendor')),
    item_id       INTEGER NOT NULL,
    name          TEXT,
    quantity      INTEGER,
    unit_buyout   INTEGER,
    buyout        INTEGER,
    time_left     TEXT,
    market_value  INTEGER,
    vendor_sell   INTEGER,
    sold_per_day  REAL,
    discount_pct  REAL,
    profit        INTEGER,                       -- Forever AH's calculation, as sent (its own fee assumptions)
    days_to_sell  REAL,
    seq           INTEGER NOT NULL,              -- order Forever AH sent them in
    snapshot_at   INTEGER NOT NULL,
    fetched_at    INTEGER NOT NULL,
    PRIMARY KEY (market_id, mode, seq)
) STRICT;

-- ── margin alerts (alerts_margin.py): a cross-house flip or a craft whose net clears your floor ─────────────────
CREATE TABLE IF NOT EXISTS margin_alert (
    alert_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind              TEXT NOT NULL CHECK (kind IN ('cross','craft')),
    market_id         TEXT NOT NULL,              -- the house you buy at (cross) or sell the craft at (craft)
    target            TEXT NOT NULL,              -- cross: item key; craft: recipe id
    floor             INTEGER NOT NULL CHECK (floor > 0),   -- copper: net per unit (cross) or profit per craft (craft)
    max_age_s         INTEGER NOT NULL DEFAULT 10800 CHECK (max_age_s > 0),   -- older prices never fire it
    active            INTEGER NOT NULL DEFAULT 1,
    created_at        INTEGER NOT NULL,
    last_check_at     INTEGER,
    last_state        TEXT,                       -- fired | under | stale | missing
    last_value        INTEGER,                    -- the net / profit at the last check (None when unknown)
    last_age_s        INTEGER,                    -- age of the oldest price behind it at the last check
    last_triggered_at INTEGER
) STRICT;

-- ── your Auctionator scans (addon Auctionator.lua -> GoldIntelDB.atr; companion/importer._import_auctionator) ──
-- The lowest price of each item in the browse results of your scans and searches at an open auction house; the newest per item and house (each item has its own time). Lowest buyout only, no quantity.
CREATE TABLE IF NOT EXISTS auctionator_price (
    market_id   TEXT NOT NULL,
    item_id     INTEGER NOT NULL,
    price       INTEGER NOT NULL CHECK (price > 0),
    scanned_at  INTEGER NOT NULL,              -- ms: when Auctionator saw THIS item's price (the addon's clock; rows imported before SPEC-2 C1 may carry their record's newest time)
    imported_at INTEGER NOT NULL,
    PRIMARY KEY (market_id, item_id)
) STRICT;

-- Forever AH's 62 days of HOURLY history for the items that matter (forever_ah.backfill), in the price-source mode
CREATE TABLE IF NOT EXISTS foreverah_hourly (
    market_id   TEXT NOT NULL,
    item_id     INTEGER NOT NULL,
    hour        INTEGER NOT NULL,                -- ms, the hour's start (UTC)
    min_unit    INTEGER,
    p10_unit    INTEGER,
    median_unit INTEGER,
    quantity    INTEGER,
    PRIMARY KEY (market_id, item_id, hour)
) STRICT;
