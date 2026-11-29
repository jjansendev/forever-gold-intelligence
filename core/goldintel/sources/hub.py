"""Shared data repo: hourly Blizzard auction snapshots published by a GitHub Action
(see data-repo/ in this repo). Lets Gold Intel get every house without Blizzard API keys.

Layout on the repo's `data` branch (format 1): manifest.json, snapshots/<house>/<scope>-<ms>.json.gz
(the Blizzard payload byte-for-byte), items.json.gz, and history/<house>/<day>.json.gz: one row per
item per finished day, computed by the same rules as our own rollups, which fills days this computer
was off (and gives a new install the repo's whole history window). Each payload's sha256 is checked before import,
and it is stored exactly like a local `sync-blizzard` (source blizzard_api, observed at Blizzard's
Last-Modified time), so batch de-duplication works across both paths; the batch note names the repo.
Daily history rows from the repo are labelled sources='repo:blizzard_api' and never replace your own.

Trust (GI-006): a sha256 only proves a file arrived intact. The repo must be on GitHub's raw host,
changing it needs a confirmation in Settings, every value is checked (hub_validate.py) and a file
with a bad value is rejected whole; gzip output is capped per file (GI-025); the recipe catalog is
swapped in one transaction (GI-024).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time

from ..db.repository import SQLiteRepository, now_ms
from ..models import clean_name
from ..market.demand import add_rows as add_demand_rows
from ..market.lifecycle import FIELDS as DEMAND_FIELDS
from ..ingest.service import IngestService
from .blizzard import house_market, item_record
from .http import HttpClient, gunzip_limited
from . import hub_validate as hv

log = logging.getLogger("goldintel.hub")
DEFAULT_REPO = "jjansendev/Gold-Intel-Database"
FORMAT = 1
MAX_FILES_PER_RUN = 120
HISTORY_FIELDS = ["min_unit", "p10_unit", "median_unit", "mean_unit", "max_unit", "market_value",
                  "units_listed", "listings", "snapshots", "outliers_removed", "thin"]
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
# price_daily.sources of rows filled from the data repo: the repo's Blizzard data, told apart from
# this computer's own Blizzard sync ('blizzard_api'). Snapshot batches keep source 'blizzard_api'
# (batch de-duplication and every snapshot analysis rely on it); their note names the repo.
REPO_SOURCE = "repo:blizzard_api"


def hub_settings(repo: SQLiteRepository) -> dict:
    env = os.environ.get("GOLDINTEL_HUB")
    spec = env if env is not None else repo.get_setting("hub.repo", DEFAULT_REPO)
    enabled = bool(spec) and spec.lower() not in ("off", "none", "0")
    return {"repo": spec if enabled else "", "enabled": enabled, "from_env": env is not None}


RAW_HOST = "raw.githubusercontent.com"
_RAW_URL_RE = re.compile(r"^https://raw\.githubusercontent\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)$")


def base_url(spec: str) -> str:
    """'owner/repo' -> raw URL of its data branch. A full URL is accepted only on GitHub's raw host
    (https://raw.githubusercontent.com/owner/name/branch): the data repo supplies every price and
    recipe, so it can't be pointed at an arbitrary server."""
    spec = spec.strip().rstrip("/")
    m = _RAW_URL_RE.match(spec)
    if m and ".." not in m.groups():
        return spec + "/"
    if spec.lower().startswith(("https://", "http://")):
        raise ValueError(f"only GitHub data repos are supported: enter owner/name (or a https://{RAW_HOST}/owner/name/branch URL)")
    if not _REPO_RE.match(spec) or ".." in spec:
        raise ValueError("enter the data repo as owner/name, e.g. jjansendev/Gold-Intel-Database")
    return f"https://{RAW_HOST}/{spec}/data/"


def canonical_spec(spec: str) -> str:
    """The form stored in settings: 'owner/name' for the default data branch, else the raw URL."""
    url = base_url(spec)
    m = re.match(rf"^https://{re.escape(RAW_HOST)}/([^/]+)/([^/]+)/data/$", url)
    return f"{m.group(1)}/{m.group(2)}" if m else url.rstrip("/")


# Decompressed size limits (GI-025, gzip bomb). Largest real files (data repo, Nov 2026): history day
# 31 MB, snapshot 20 MB, recipes 3.2 MB, items 1.4 MB, manifest 0.14 MB; roughly 8x headroom.
LIMIT_MANIFEST = 16 * 1024 * 1024
LIMIT_SNAPSHOT = 192 * 1024 * 1024
LIMIT_HISTORY = 256 * 1024 * 1024
LIMIT_CATALOG = 64 * 1024 * 1024


def _gunzip(data: bytes, limit: int = LIMIT_SNAPSHOT) -> bytes:
    if data[:2] != b"\x1f\x8b":
        if len(data) > limit:
            raise ValueError(f"file too large ({len(data)} bytes > {limit})")
        return data
    return gunzip_limited(data, limit)


def sync_hub(repo: SQLiteRepository, spec: str, http: HttpClient | None = None, now=now_ms) -> dict:
    """Download snapshots not imported yet. Returns a summary; raises on an unusable manifest."""
    http = http or HttpClient(retries=2)
    base = base_url(spec)
    # Query string sidesteps the raw CDN's ~5 min cache for the small manifest only.
    m = json.loads(_gunzip(http.get(base + "manifest.json", {"t": now() // 60_000}).body, LIMIT_MANIFEST))
    if not isinstance(m, dict) or m.get("format") != FORMAT:
        raise ValueError(f"data repo uses format {m.get('format') if isinstance(m, dict) else None!r}; this Gold Intel reads format {FORMAT}. Update Gold Intel.")
    hv.check_manifest(m)                         # whole manifest rejected on any bad entry
    region = str(m.get("region") or "us")
    done = set(repo.get_setting("hub.imported", []) or [])
    listed = {s["sha256"] for s in m.get("snapshots", [])}
    todo = [s for s in sorted(m.get("snapshots", []), key=lambda s: s["last_modified"]) if s["sha256"] not in done]
    use = HouseFilter(repo, region)
    skipped = [s for s in todo if not use.snapshot(s)]
    todo = [s for s in todo if use.snapshot(s)]      # skipped files stay un-imported: fetched if a house gets used
    ing = IngestService(repo)
    results, errors, accepted = [], [], 0
    for s in todo[:MAX_FILES_PER_RUN]:
        try:
            raw = _gunzip(http.get(base + s["path"]).body, LIMIT_SNAPSHOT)
            if hashlib.sha256(raw).hexdigest() != s["sha256"]:
                raise ValueError("checksum mismatch")
            target = house_market(repo, region, int(s["house_id"]), str(s.get("house_name") or ""))
            res = ing.import_bytes("blizzard_api", raw, market_id=target, observed_at=int(s["last_modified"]),
                                   scope=s["scope"], note=f"data repo {spec} · house {s['house_id']} {s.get('house_name', '')}")
            repo.commit()                    # never carry an open write into the next download (GI-018)
            results.append(res)
            accepted += res.accepted
            done.add(s["sha256"])
        except Exception as e:  # noqa: BLE001 - one bad file must not stop the rest
            _rollback(repo)                  # a half-written file is retried next time, not left locking the DB
            errors.append(f"{s.get('path')}: {e}")
    # Remember only what's still listed, so the setting stays small.
    repo.set_setting("hub.imported", sorted(done & listed))

    hist = import_history(repo, m, base, region, http, now(), use)
    errors += hist.pop("errors")

    items_added = 0
    meta = m.get("items") or {}
    if meta.get("sha256") and meta["sha256"] != repo.get_setting("hub.items_sha"):
        try:
            raw = _gunzip(http.get(base + meta.get("path", "items.json.gz")).body, LIMIT_CATALOG)
            if hashlib.sha256(raw).hexdigest() != meta["sha256"]:
                raise ValueError("items checksum mismatch")
            doc = json.loads(raw)
            hv.check_items(doc)                  # before any write: a bad file changes nothing
            items_added = _import_items(repo, doc)
            repo.set_setting("hub.items_sha", meta["sha256"])
        except Exception as e:  # noqa: BLE001
            repo.conn.rollback()
            errors.append(f"items: {e}")
    recipes_added = 0
    rmeta = m.get("recipes") or {}
    if rmeta.get("sha256") and rmeta["sha256"] != repo.get_setting("hub.recipes_sha"):
        try:
            raw = _gunzip(http.get(base + rmeta.get("path", "recipes.json.gz")).body, LIMIT_CATALOG)
            if hashlib.sha256(raw).hexdigest() != rmeta["sha256"]:
                raise ValueError("recipes checksum mismatch")
            recipes_added = import_recipe_catalog(repo, json.loads(raw))   # validates; all or nothing
            repo.set_setting("hub.recipes_sha", rmeta["sha256"])
        except Exception as e:  # noqa: BLE001
            errors.append(f"recipes: {e}")
    repo.commit()
    return {"manifest_at": m.get("generated_at"), "recipes": recipes_added, "listed": len(listed), "new_files": len(results),
            "remaining": max(0, len(todo) - MAX_FILES_PER_RUN), "accepted": accepted, "items_updated": items_added,
            "history_days": hist["days"], "history_rows": hist["rows"],
            "skipped_files": len(skipped), "skipped_history": hist.get("skipped", 0),
            "skipped_houses": sorted({int(s["house_id"]) for s in skipped}), "all_houses": use.all_houses,
            "errors": errors[:20], "repo_errors": (m.get("errors") or [])[:10],
            "batch_ids": [r.batch_id for r in results if r.batch_id], "attribution": m.get("attribution")}


class HouseFilter:
    """Which of the data repo's 15 houses to import. Only houses you use are worth the disk and CPU
    (80% of a sync round went to houses nobody trades on):

    - a house matched to one of your markets (non-provisional: your characters' houses and any house
      you scanned, neutral included, once matching paired it) is always imported;
    - an unmatched (provisional) house is imported only while matching needs it: a snapshot within
      2 h of the latest addon scan of a same-faction market of yours that has no house matched yet;
    - everything is imported while Gold Intel doesn't know your houses yet (no market of yours at all,
      e.g. data repo only, addon never imported), or when "Import all houses" is on in Settings
      (setting hub.all_houses).
    Unused houses' existing data ages out as before (maintenance.py: 6 h raw, 35 days of history)."""

    def __init__(self, repo: SQLiteRepository, region: str) -> None:
        from .house_match import WINDOW_MS
        self.repo, self.region, self.window = repo, region, WINDOW_MS
        self.all_houses = bool(repo.get_setting("hub.all_houses", False))
        self.known = bool(repo.one("SELECT 1 FROM market WHERE provisional=0 LIMIT 1"))
        self._market: dict[int, object] = {}
        # your markets still waiting for a house: faction -> latest complete addon scan time
        self.unmatched: dict[str | None, int] = {}
        for r in repo.query(
                """SELECT m.faction, MAX(b.observed_at) AS at FROM market m JOIN ingest_batch b ON b.market_id=m.market_id
                   WHERE m.provisional=0 AND b.source='addon' AND b.complete=1
                     AND m.market_id NOT IN (SELECT market_id FROM market_alias WHERE source='blizzard' AND verified=1)
                   GROUP BY m.market_id"""):
            self.unmatched[r["faction"]] = max(self.unmatched.get(r["faction"], 0), int(r["at"]))

    def market(self, house_id: int, name: str):
        if house_id not in self._market:
            self._market[house_id] = self.repo.get_market(house_market(self.repo, self.region, house_id, name))
        return self._market[house_id]

    def house(self, house_id: int, name: str) -> bool:
        mk = self.market(house_id, name)
        return self.all_houses or not self.known or mk is None or not mk.provisional

    def snapshot(self, s: dict) -> bool:
        hid, name = int(s["house_id"]), str(s.get("house_name") or "")
        if self.house(hid, name):
            return True
        at = self.unmatched.get(self.market(hid, name).faction)
        return at is not None and abs(int(s["last_modified"]) - at) <= self.window

    def history(self, h: dict) -> bool:
        return self.house(int(h["house_id"]), str(h.get("house_name") or ""))


def import_history(repo: SQLiteRepository, m: dict, base: str, region: str, http: HttpClient, now: int,
                   use: HouseFilter | None = None) -> dict:
    """Fill price_daily (and demand2_daily) from the repo's finished days. A day this computer already
    has from its own scans (addon or more Blizzard snapshots) is left alone. Houses `use` rejects are
    skipped and not marked done, so they come in if you start using one."""
    from ..market.history import confidence
    done = set(repo.get_setting("hub.history_done", []) or [])
    listed = {h["sha256"] for h in m.get("history") or []}
    if not repo.get_setting("hub.history_rematch_v1"):
        # Matching a house to your market used to delete its history: fetch those days again once
        for h in m.get("history") or []:
            mk = repo.get_market(house_market(repo, region, int(h["house_id"]), str(h.get("house_name") or "")))
            if mk and not mk.provisional:
                done.discard(h["sha256"])
        repo.set_setting("hub.history_rematch_v1", True)
    days = rows = skipped = 0
    errors: list[str] = []
    for h in sorted(m.get("history") or [], key=lambda h: (-int(h["day"]), int(h["house_id"]))):
        if h["sha256"] in done:
            continue
        if use is not None and not use.history(h):
            skipped += 1
            continue
        try:
            raw = _gunzip(http.get(base + h["path"]).body, LIMIT_HISTORY)
            if hashlib.sha256(raw).hexdigest() != h["sha256"]:
                raise ValueError("checksum mismatch")
            doc = json.loads(raw)
            if not isinstance(doc, dict) or doc.get("fields") != HISTORY_FIELDS:
                raise ValueError("unknown history layout; update Gold Intel")
            hv.check_history(doc, HISTORY_FIELDS, DEMAND_FIELDS)   # whole file rejected on any bad value
            market = house_market(repo, region, int(h["house_id"]), str(h.get("house_name") or ""))
            day = int(doc["day"])
            have = {r["item_key"]: (r["sources"], r["snapshots"] or 0) for r in repo.query(
                "SELECT item_key, sources, snapshots FROM price_daily WHERE market_id=? AND day=?", (market, day))}
            # one executemany per file (was one INSERT per row, its SQL rebuilt each time)
            i_snap, i_thin = HISTORY_FIELDS.index("snapshots"), HISTORY_FIELDS.index("thin")
            keep = [i for i, f in enumerate(HISTORY_FIELDS) if f != "thin"]
            cols = ["market_id", "item_key", "day"] + [HISTORY_FIELDS[i] for i in keep] + ["sources", "confidence", "computed_at"]
            confs: dict[tuple, float] = {}
            put = []
            for key, v in (doc.get("items") or {}).items():
                own = have.get(key)
                # your own data (addon, more Blizzard snapshots) always wins; a repo row only replaces
                # a thinner Blizzard-only or earlier repo row
                if own and (own[0] not in ("blizzard_api", REPO_SOURCE) or own[1] >= v[i_snap]):
                    continue
                ck = (v[i_snap], bool(v[i_thin]))
                if ck not in confs:
                    confs[ck] = confidence("blizzard_api", ck[0], ck[1], 0, 1).score
                put.append((market, key, day, *[v[i] for i in keep], REPO_SOURCE, confs[ck], now))
            if put:
                upd = ", ".join(f"{k}=excluded.{k}" for k in cols if k not in ("market_id", "item_key", "day"))
                repo.conn.executemany(f"INSERT INTO price_daily ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)}) "
                                      f"ON CONFLICT(market_id, item_key, day) DO UPDATE SET {upd}", put)
            # demand v2 (market/lifecycle.py, same classifier in the data repo); the old "demand"
            # field counted expiries as sales and is ignored
            d2, f2 = doc.get("demand2") or {}, doc.get("demand2_fields")
            if d2 and f2 == DEMAND_FIELDS:
                add_demand_rows(repo, market, day, "repo", {k: v for k, v in d2.items()
                                                            if isinstance(v, list) and len(v) == len(DEMAND_FIELDS)},
                                replace=True)
            repo.commit()                    # one file at a time: never hold the write lock for long
            done.add(h["sha256"])
            days += 1
            rows += len(put)
        except Exception as e:  # noqa: BLE001 - one bad file must not stop the rest
            _rollback(repo)                  # nothing of a bad file is kept; no write held across the next download
            errors.append(f"{h.get('path')}: {e}")
    repo.set_setting("hub.history_done", sorted(done & listed))
    # how deep the published history is (every listed day is imported; the repo keeps history_days)
    pub = sorted({int(h["day"]) for h in m.get("history") or []})
    repo.set_setting("hub.history_published", {"days": len(pub), "first_day": pub[0] if pub else None,
                                               "last_day": pub[-1] if pub else None, "keeps_days": m.get("history_days")})
    if days:
        repo.set_setting("rollup_version", now)      # tools and caches see the new history
    return {"days": days, "rows": rows, "errors": errors, "skipped": skipped}


def _rollback(repo) -> None:
    conn = getattr(repo, "conn", None)
    if conn is not None and conn.in_transaction:
        try:
            conn.rollback()
        except Exception as exc:  # noqa: BLE001
            log.warning("data repo: rollback failed: %s", exc)


def ensure_recipe_catalog(repo: SQLiteRepository, http: HttpClient | None = None, now=now_ms) -> str | None:
    """Download the recipe database straight away when it's missing (the planner needs it; the regular
    sync may be off or not have run yet). Returns an error message, or None when it's there."""
    if repo.one("SELECT 1 FROM recipe_catalog LIMIT 1"):
        return None
    last = repo.get_setting("hub.recipes_try") or {}
    if now() - (last.get("at") or 0) < 10 * 60_000:
        return last.get("error")
    cfg = hub_settings(repo)
    http = http or HttpClient()
    try:
        base = base_url(cfg["repo"] or DEFAULT_REPO)
        m = json.loads(_gunzip(http.get(base + "manifest.json").body, LIMIT_MANIFEST))
        if not isinstance(m, dict):
            raise ValueError("unreadable manifest")
        hv.check_manifest(m)
        rmeta = m.get("recipes") or {}
        if not rmeta.get("sha256"):
            raise ValueError("the data repo has no recipe database yet")
        raw = _gunzip(http.get(base + rmeta.get("path", "recipes.json.gz")).body, LIMIT_CATALOG)
        if hashlib.sha256(raw).hexdigest() != rmeta["sha256"]:
            raise ValueError("checksum mismatch")
        import_recipe_catalog(repo, json.loads(raw))
        repo.set_setting("hub.recipes_sha", rmeta["sha256"])
        repo.set_setting("hub.recipes_try", {"at": now(), "error": None})
        return None
    except Exception as e:  # noqa: BLE001
        err = f"couldn't download the recipe database: {e}"
        repo.set_setting("hub.recipes_try", {"at": now(), "error": err})
        return err


def import_recipe_catalog(repo: SQLiteRepository, payload: dict) -> int:
    """Replace the recipe catalog (every Forever profession recipe and its thresholds)."""
    if not isinstance(payload, dict) or payload.get("format") != 1 or not isinstance(payload.get("recipes"), list):
        raise ValueError("unknown recipes format")
    hv.check_recipes(payload)                    # every field typed and in range, or nothing changes
    build = payload.get("build")
    # build every row before touching the tables (GI-024: a bad file used to empty the catalog)
    # names as plain text (GI-112): the data repo's names reach the game's tooltips and the data file
    rows = [(r["id"], clean_name(r["name"]), r["profession"], r["skill"], json.dumps(r["reagents"]),
             (r.get("makes") or [None, None])[0], (r.get("makes") or [None, None])[1], r.get("orange"),
             r.get("orange_source"), r["yellow"], r["green"], r["grey"], r.get("learn") or "trainer",
             r.get("teach_item"), r.get("teach_skill"), build, r.get("cooldown_ms")) for r in payload["recipes"]]
    item_rows = [(int(k), clean_name(v.get("name")), v.get("buy"), v.get("sell"), v.get("q"), v.get("ilvl"), v.get("cls"), v.get("sub"))
                 + _gear_columns(v) for k, v in (payload.get("items") or {}).items()]
    if not rows and repo.one("SELECT 1 FROM recipe_catalog LIMIT 1"):
        raise ValueError("the recipe database has no recipes; keeping the current one")
    if not item_rows and repo.one("SELECT 1 FROM catalog_item LIMIT 1"):
        raise ValueError("the recipe database has no items; keeping the current one")
    c = repo.conn
    if c.in_transaction:
        repo.commit()                            # start clean: the catalog swap is its own transaction
    try:
        _replace_catalog(repo, c, rows, item_rows, payload)
    except BaseException:
        c.rollback()                             # never leave a half-replaced (or empty) catalog
        raise
    repo.commit()
    return len(rows)


def _replace_catalog(repo: SQLiteRepository, c, rows: list, item_rows: list, payload: dict) -> None:
    c.execute("DELETE FROM recipe_catalog")
    c.executemany("""INSERT OR REPLACE INTO recipe_catalog (recipe_id, name, profession, skill_line, reagents, makes_item,
                     makes_qty, orange, orange_source, yellow, green, grey, learn, teach_item, teach_skill, build,
                     cooldown_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", rows)
    c.execute("DELETE FROM catalog_item")
    c.executemany("INSERT OR REPLACE INTO catalog_item (item_id, name, buy, sell, quality, item_level, class_id, subclass_id, "
                  "inv_type, allow_class, req_level, armor, stats, dmg_min, dmg_max, speed_ms, random_stats) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", item_rows)
    # same write as repo.set_setting, without its commit: the swap stays one transaction
    c.execute("INSERT INTO user_setting (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
              ("catalog.gear_fields", json.dumps(payload.get("gear_fields"))))
    # quality / item level / class from Forever's own data (Retail's static data differs for some items)
    c.execute("""UPDATE item SET
                   quality=COALESCE((SELECT k.quality FROM catalog_item k WHERE k.item_id=item.item_id), quality),
                   item_level=COALESCE((SELECT k.item_level FROM catalog_item k WHERE k.item_id=item.item_id), item_level),
                   class_id=COALESCE((SELECT k.class_id FROM catalog_item k WHERE k.item_id=item.item_id), class_id),
                   subclass_id=COALESCE((SELECT k.subclass_id FROM catalog_item k WHERE k.item_id=item.item_id), subclass_id)
                 WHERE verification!='confirmed' AND item_id IN (SELECT item_id FROM catalog_item)""")
    # Forever's own item data is the authority for vendor prices (replaces Retail values from the
    # API's static data) and fills names the AH data lacks
    c.execute("""UPDATE item SET vendor_sell=(SELECT k.sell FROM catalog_item k WHERE k.item_id=item.item_id)
                 WHERE item_id IN (SELECT item_id FROM catalog_item WHERE sell IS NOT NULL)
                   AND verification!='confirmed'""")
    c.execute("""UPDATE item SET vendor_sell=NULL WHERE source='blizzard_static_retail' AND verification!='confirmed'
                   AND item_id NOT IN (SELECT item_id FROM catalog_item WHERE sell IS NOT NULL)""")
    c.execute("""UPDATE item SET name=(SELECT k.name FROM catalog_item k WHERE k.item_id=item.item_id)
                 WHERE name IS NULL AND item_id IN (SELECT item_id FROM catalog_item WHERE name IS NOT NULL)""")
    c.execute("""INSERT OR IGNORE INTO item (item_id, name, vendor_sell, source, verification, updated_at)
                 SELECT k.item_id, k.name, k.sell, 'forever_client', 'reported', ? FROM catalog_item k
                 WHERE k.item_id IN (SELECT DISTINCT CAST(item_key AS INTEGER) FROM price_daily)""", (now_ms(),))
    # your characters' recipes: fill the skill colours the addon couldn't see
    c.execute("""UPDATE recipe SET skill_orange=COALESCE(skill_orange, (SELECT orange FROM recipe_catalog k WHERE k.recipe_id=recipe.recipe_id)),
                   skill_yellow=COALESCE(skill_yellow, (SELECT yellow FROM recipe_catalog k WHERE k.recipe_id=recipe.recipe_id)),
                   skill_green=COALESCE(skill_green, (SELECT green FROM recipe_catalog k WHERE k.recipe_id=recipe.recipe_id)),
                   skill_grey=COALESCE(skill_grey, (SELECT grey FROM recipe_catalog k WHERE k.recipe_id=recipe.recipe_id))
                 WHERE recipe_id IN (SELECT recipe_id FROM recipe_catalog)""")


def _gear_columns(v: dict) -> tuple:
    """recipes.json.gz gear fields (data repo build_gear) -> catalog_item's gear columns. A field the
    client data didn't have stays NULL (unknown), so Upgrades for you never scores an invented 0."""
    if not v.get("inv"):
        return (None,) * 9
    st = v.get("st")
    stats = json.dumps({"base": st, "equip": v.get("fx") or {}}, sort_keys=True) if isinstance(st, dict) else None
    dmg = v.get("dmg") if isinstance(v.get("dmg"), list) and len(v["dmg"]) == 2 else [None, None]
    return (v.get("inv"), v.get("acls"), v.get("req"), v.get("armor"), stats, dmg[0], dmg[1], v.get("spd"), v.get("rnd"))


def _import_items(repo: SQLiteRepository, items: dict) -> int:
    """Fill names/vendor prices without overwriting what the addon saw in-game."""
    have = {r["item_id"]: r for r in repo.query("SELECT item_id, name, source FROM item")}
    n = 0
    for k, d in items.items():
        if not isinstance(d, dict) or d.get("missing") or not d.get("source"):
            continue
        iid = int(k)
        cur = have.get(iid)
        if cur and cur["name"] and not str(cur["source"] or "").startswith("blizzard_static"):
            continue
        item_record(repo, iid, d, d["source"], int(d.get("fetched_at") or now_ms()))
        n += 1
    return n


def hub_sync_once(db_path: str, http: HttpClient | None = None, now=now_ms) -> dict:
    """One cycle: import new snapshots -> match houses -> rollups -> prune -> alerts. Never raises."""
    from ..flipping.engine import check_alerts
    from ..maintenance import prune
    from ..services import Services
    from .house_match import match_houses
    repo = None
    try:
        repo = SQLiteRepository(db_path)        # inside the try: "never raises" includes a busy database
        cfg = hub_settings(repo)
        if not cfg["enabled"]:
            return {"state": "off"}
        r = sync_hub(repo, cfg["repo"], http, now)
        rolled = 0
        if r["batch_ids"]:
            match_houses(repo, now())
            svc = Services(repo, now)
            rolled = svc.refresh_rollups(batch_ids=r["batch_ids"])
            prune(repo, now())
            try:                       # new snapshots can settle what happened to your own auctions
                from ..market.calibration import refresh as calibrate
                calibrate(repo, now())
            except Exception as e:  # noqa: BLE001
                log.warning("demand calibration: %s", e)
            from .. import alerts
            if alerts.ARRIVAL_HOOKS:            # deals and undercuts on the new snapshots, right away
                alerts.evaluate_now(repo, "data repo sync")
            else:
                check_alerts(repo, svc.h, now())
        out = {**{k: v for k, v in r.items() if k != "batch_ids"}, "rollups": rolled, "at": now(), "state": "ok"}
        repo.set_setting("hub.last", out)
        return out
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        if "HTTP 404" in msg:
            msg = "data repo not found or not public yet (no data branch). Check the name, or run its workflow once."
        elif "urlopen error" in msg or "timed out" in msg:
            msg = "couldn't reach raw.githubusercontent.com (offline or blocked); will retry in 15 minutes"
        log.warning("data repo sync failed: %s", msg)
        out = {"state": "error", "error": msg, "at": now()}
        try:
            if repo is not None:
                repo.set_setting("hub.last", out)
        except Exception as exc:  # noqa: BLE001
            log.warning("data repo: couldn't record the sync error: %s", exc)
        return out
    finally:
        if repo is not None:
            repo.close()


def hub_is_fresh(repo: SQLiteRepository, now: int, within_ms: int = 2 * 3_600_000) -> bool:
    """True when the data repo delivered recently, so a local Blizzard sync would only duplicate it."""
    last = repo.get_setting("hub.last") or {}
    return last.get("state") == "ok" and last.get("manifest_at") is not None and now - int(last["manifest_at"]) < within_ms


PUBLISH_EVERY_MS = 3_600_000
PUBLISH_SLACK_MS = 6 * 60_000        # GitHub starts scheduled runs a few minutes late; a run takes a few


def next_check_s(r: dict, now: int, every_s: float) -> float:
    """When to look again: just after the repo's next hourly publish rather than on a fixed 15-minute
    beat (fresher data, fewer requests). Still within [1 min, every_s]; more work left -> soon."""
    if r.get("state") != "ok":
        return every_s
    if r.get("remaining"):
        return 60
    at = r.get("manifest_at")
    if not at:
        return every_s
    nxt = int(at) + PUBLISH_EVERY_MS + PUBLISH_SLACK_MS
    while nxt <= now:
        nxt += 10 * 60_000                # late publish: keep checking every 10 minutes
    return max(60.0, min(every_s, (nxt - now) / 1000))


class HubWorker:
    """Checks the data repo every 15 minutes (the manifest is a few KB; files download once)."""

    def __init__(self, db_path: str, every_s: float = 900, first_delay_s: float = 20) -> None:
        self.db_path, self.every_s, self.first_delay_s = db_path, every_s, first_delay_s
        self._wake = threading.Event()
        self._lock = threading.Lock()

    def trigger(self) -> None:
        self._wake.set()

    def run_now(self) -> dict:
        with self._lock:
            return hub_sync_once(self.db_path)

    def start(self) -> threading.Thread:
        from .. import supervisor

        def loop(w: "supervisor.Worker") -> None:
            self._wake.wait(self.first_delay_s)
            while True:
                self._wake.clear()
                ok, r = w.run(self.run_now)
                r = r or {"state": "error"}
                if r.get("state") == "ok":
                    log.info("data repo: %s new files, %s observations", r.get("new_files"), r.get("accepted"))
                elif r.get("state") == "error" and ok:
                    w.soft_error(r.get("error") or "error")     # offline etc.: its own 15-minute retry
                self._wake.wait(w.wait_s(next_check_s(r, now_ms(), self.every_s)))
                time.sleep(0.5)

        return supervisor.spawn("hub", loop)
