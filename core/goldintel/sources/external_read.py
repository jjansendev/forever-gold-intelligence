"""The READ side of third-party sales figures (sources/external_sales.py downloads them; docs/EXTERNAL_SALES.md).

A leaf module on purpose: market/demand.py and market/expiry.py import it, so it imports nothing from the market
layer or the sync code (tests/test_import_graph.py). config() says which sources are on; figures() gives the newest
stored figures of a house's items, cached until the next import.
"""
from __future__ import annotations

import contextlib
import json
import logging
import threading
from typing import TYPE_CHECKING, Any, Iterator

if TYPE_CHECKING:                       # annotations only: a runtime import would close an import cycle
    from ..db.repository import SQLiteRepository

log = logging.getLogger("goldintel.external_sales")

# settings (user_setting). Inputs of computed results: part of services/prebuilt's stamp.
UMBRAL = "external_sales.umbral"            # default off
TSM = "external_sales.tsm"                  # default off
REALM_SLUG = "tsm.realm_slug"               # default "" = region file only
DEMAND = "demand.external"                  # default on once a source is on (None = on)
STAMP = "external_sales.stamp"              # bumped at every import that stored rows: the read cache's key
UMBRAL_HOME = "https://umbralmarket.com/forever"
TSM_HOME = "https://tradeskillmaster.com"
CREDITS = {
    "umbral": {"text": "Data by Umbral Market", "url": UMBRAL_HOME},
    "tsm": {"text": "Pricing data from TradeSkillMaster", "url": TSM_HOME},
    "foreverah": {"text": "Auction data from Forever AH · Blizzard Battle.net API", "url": "https://forever-ah.com"},
}
SOURCE_LABEL = {"umbral": "TSM via Umbral Market", "tsm": "TradeSkillMaster"}
# demand_external kinds (market/demand.external_kind) -> the source whose figures shaped the row, so a payload credits
# exactly the providers it shows: "house" = TSM's per-house figure IS the rate, "prior" = blended in as a weak prior,
# "flag_house" = Gold Intel's own number, 5x+ away from TSM's per-house figure (both via Umbral: both credits),
# "flag" = Gold Intel's own number, 5x+ away from TSM's REGION figure (TradeSkillMaster's credit only).
KIND_SOURCE = {"house": "umbral", "prior": "umbral", "flag_house": "umbral", "flag": "tsm"}
MAX_AGE_DAYS = 3                            # older figures are not attached to an estimate (shown on the item page)
REGIONS = ("us", "eu")


CONFIG_MEMO_S = 5.0                         # like demand._calibration_info: another connection's change is seen within 5 s

# ── own-only scope (0.26.0 review H4) ───────────────────────────────────────────────────────────────────────
# Inside `own_only()` (this thread only) every source reads as off: config() says so, so demand.estimate /
# estimate_market, expiry and every builder that reads them see Gold Intel's own inference only, whatever the
# settings. The in-game data file is built inside it (companion/datafile.build), so no TSM / Umbral figure, and no
# number derived from one, reaches the file. The memoised results a build could reuse are keyed on suppressed()
# (services._memo_key, services/crossah, market/analysis, services/prebuilt.input_stamp, opportunities.current_build).
_LOCAL = threading.local()


@contextlib.contextmanager
def own_only() -> Iterator[None]:
    """Third-party figures off for this thread while the block runs (nests)."""
    _LOCAL.depth = getattr(_LOCAL, "depth", 0) + 1
    try:
        yield
    finally:
        _LOCAL.depth -= 1


MARKET_SOURCE = "market.source"            # sources/umbral_market.SETTING (not imported: that module imports ingest)


def suppressed() -> bool:
    """True inside own_only() on this thread."""
    return getattr(_LOCAL, "depth", 0) > 0


def _off(cfg: dict | None = None) -> dict:
    return {"umbral": False, "tsm": False, "any": False, "demand": False,
            "demand_setting": (cfg or {}).get("demand_setting"), "slug": (cfg or {}).get("slug", ""),
            "stamp": (cfg or {}).get("stamp", 0), "_where": {}, "suppressed": True}


def config(repo: SQLiteRepository) -> dict:
    """{umbral, tsm, any, demand (the evidence switch in effect), slug, stamp}: one read, memoised on the connection for
    CONFIG_MEMO_S seconds and until this connection writes (total_changes), so per-item loops issue no statement (the
    statement budgets of tests/test_perf_budget.py hold with the sources off). Inside own_only(): everything off."""
    if suppressed():
        return _off()
    import time
    conn = getattr(repo, "conn", None)
    mono = time.monotonic()
    state = (id(conn), getattr(conn, "total_changes", None)) if conn is not None else None
    memo = repo.__dict__.get("_xsales_cfg")
    if state is not None and memo is not None and memo[0] == state and mono - memo[1] < CONFIG_MEMO_S:
        return memo[2]
    vals: dict[str, Any] = {}
    try:
        for r in repo.query("SELECT key, value FROM user_setting WHERE key IN (?,?,?,?,?,?)",
                            (UMBRAL, TSM, REALM_SLUG, DEMAND, STAMP, MARKET_SOURCE)):
            vals[r["key"]] = json.loads(r["value"])
    except Exception:  # noqa: BLE001 - no settings table: everything off
        vals = {}
    # market.source = "umbral" (sources/umbral_market.py): Umbral is then the price source, so its download is on
    # and its TSM sales figures are the sell-speed evidence (there are no listings to infer sales from)
    # "foreverah": Forever AH is the price source and sales speed keeps TSM's recorded sales relayed by Umbral (the
    # owner's choice, 2026-12-13), so Umbral's download stays on for those figures
    as_market = vals.get(MARKET_SOURCE) in ("umbral", "foreverah")
    um, ts = vals.get(UMBRAL) is True or as_market, vals.get(TSM) is True
    dem = True if as_market else vals.get(DEMAND)
    out: dict[str, Any] = {"umbral": um, "tsm": ts, "any": um or ts, "demand": (um or ts) and dem is not False,
                           "demand_setting": dem, "slug": vals.get(REALM_SLUG) or "", "stamp": vals.get(STAMP) or 0,
                           "_where": {}}           # market -> (house, region), for figures(): read once per memo
    if state is not None:
        repo.__dict__["_xsales_cfg"] = (state, mono, out)
    return out


# ── areas ──────────────────────────────────────────────────────────────────────────────────────────────────
def house_area(region: str, house_id: int) -> str:
    return f"{region}:house:{int(house_id)}"


def realm_area(region: str, slug: str) -> str:
    return f"{region}:realm:{slug}"


def market_house(repo: SQLiteRepository, market_id: str) -> tuple[str, int] | None:
    """(region, Blizzard house id) of a Gold Intel market: its Blizzard alias (us:house:113, verified first), or the
    id itself when it is a house market (forever.us.house-113). None when the market has no known Blizzard house
    (nothing is guessed from rulesets or names)."""
    from ..markets import parse_blizzard_house
    if not market_id:
        return None
    try:
        rows = repo.query("SELECT external_id FROM market_alias WHERE source='blizzard' AND market_id=? "
                          "ORDER BY verified DESC, external_id LIMIT 1", (market_id,))
    except Exception:  # noqa: BLE001
        rows = []
    for ref in ([rows[0]["external_id"]] if rows else []) + [market_id]:
        try:
            region, hid = parse_blizzard_house(ref)
        except ValueError:
            continue
        if region in REGIONS:
            return region, hid
    return None


def market_region(repo: SQLiteRepository, market_id: str) -> str | None:
    h = market_house(repo, market_id)
    if h:
        return h[0]
    try:
        r = repo.one("SELECT region FROM market WHERE market_id=?", (market_id,))
    except Exception:  # noqa: BLE001
        r = None
    reg = (r["region"] if r else None) or (str(market_id).split(".")[1] if str(market_id).count(".") >= 2 else None)
    return reg if reg in REGIONS else None


# ── reading ────────────────────────────────────────────────────────────────────────────────────────────────
# (db, area, source, scope, day_from, stamp) -> {item_key: row tuple}; emptied at every store()
_CACHE: dict[tuple, dict[str, tuple]] = {}
_CACHE_MAX = 16
_COLS = "item_key, day, sold_per_day, sale_rate, avg_sale_copper, market_value, historical, source_updated_at, fetched_at"


def _area_rows(repo: SQLiteRepository, source: str, scope: str, area: str, day_from: int, stamp) -> dict[str, tuple]:
    """{item_key: newest row tuple (day >= day_from)} of one area, cached per database until the next import."""
    key = (getattr(repo, "cache_id", None) or getattr(repo, "path", None) or id(repo), source, scope, area, day_from, stamp)
    hit = _CACHE.get(key)
    if hit is not None:
        return hit
    out: dict[str, tuple] = {}
    cur = repo.conn.cursor()
    cur.row_factory = None
    for r in cur.execute(f"SELECT {_COLS} FROM external_sales WHERE source=? AND scope=? AND area=? AND day>=? "
                         "ORDER BY day", (source, scope, area, day_from)):
        out[r[0]] = r                              # ordered by day: the newest day wins
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.clear()
    _CACHE[key] = out
    return out


def _fig(source: str, scope: str, r: tuple | None, now: int) -> dict | None:
    if r is None:
        return None
    upd = r[7]
    return {"source": source, "source_label": SOURCE_LABEL[source], "scope": scope,
            "sold_per_day": r[2], "sale_rate": r[3], "avg_sale": r[4], "market_value": r[5], "historical": r[6],
            "day": r[1], "updated_at": upd, "fetched_at": r[8],
            "age_h": round((now - upd) / 3_600_000, 1) if upd else None,
            "field_scope": ({"sold_per_day": "house", "sale_rate": "region", "avg_sale": "region",
                             "market_value": "house"} if source == "umbral" else
                            {k: scope for k in ("sold_per_day", "sale_rate", "avg_sale", "market_value", "historical")}),
            "credits": credits_for([source])}


def credits_for_kinds(kinds) -> list[dict]:
    """[{text, url}] for the demand_external kinds a payload shows (KIND_SOURCE)."""
    src: list[str] = []
    for k in kinds:
        s = KIND_SOURCE.get(k) if k else None
        if s and s not in src:
            src.append(s)
    return credits_for(src)


def credits_table() -> dict:
    """The credits per source and per demand_external kind (GET /api/external-sales/status `credits_table`), for pages
    whose payload cannot carry top-level credits (the bare-list /api/items)."""
    return {"sources": {s: dict(c) for s, c in CREDITS.items()},
            "by_kind": {k: credits_for_kinds([k]) for k in KIND_SOURCE}}


def credits_for(sources) -> list[dict]:
    """[{text, url}] for the sources whose numbers a payload carries (Umbral's sales figures are TSM's: both)."""
    out: list[dict] = []
    for s in sources:
        for c in ([CREDITS["umbral"], CREDITS["tsm"]] if s == "umbral" else [CREDITS.get(s)]):
            if c and c not in out:
                out.append(dict(c))
    return out


def figures(repo: SQLiteRepository, market_id: str, keys, now: int, max_age_days: int = MAX_AGE_DAYS) -> dict[str, dict]:
    """{item_key: {"house": fig|None, "region": fig|None, "credits": [...]}} for the keys of `market_id` that have an
    external figure no older than max_age_days (by the source's own update day). Base items only (`id`); a variant key
    gets nothing (never flattened). Sources that are off contribute nothing; cached until the next import."""
    cfg = config(repo)
    if not cfg["any"] or not market_id:
        return {}
    today = now // 86_400_000
    day_from = today - max_age_days
    where = cfg.get("_where")
    hit = where.get(market_id) if where is not None else None
    if hit is None:
        h = market_house(repo, market_id)
        hit = (h, h[0] if h else market_region(repo, market_id))
        if where is not None:
            where[market_id] = hit
    h, region = hit
    try:
        house = (_area_rows(repo, "umbral", "house", house_area(*h), day_from, cfg["stamp"])
                 if cfg["umbral"] and h else {})
        reg = _area_rows(repo, "tsm", "region", region, day_from, cfg["stamp"]) if cfg["tsm"] and region else {}
    except Exception as e:  # noqa: BLE001 - before migration 22: nothing to attach
        log.debug("external sales: unreadable: %s", e)
        return {}
    keys = list(house) + [k for k in reg if k not in house] if keys is None else [str(k) for k in keys]
    out: dict[str, dict] = {}
    for k in keys:
        if "|" in k:
            continue
        hf = _fig("umbral", "house", house.get(k), now)
        rf = _fig("tsm", "region", reg.get(k), now)
        if hf is None and rf is None:
            continue
        out[k] = {"house": hf, "region": rf,
                  "credits": credits_for([f["source"] for f in (hf, rf) if f])}
    return out


def region_sale_rate(repo: SQLiteRepository, market_id: str, item_key: str, now: int) -> dict | None:
    """TSM's REGION sale rate (share of auctions that sell) for an item at this house's region: TSM's own file first,
    else the region value Umbral carries on the house row. None when neither is on, recent or known."""
    f = figures(repo, market_id, [str(item_key)], now).get(str(item_key))
    if not f:
        return None
    for fig in (f["region"], f["house"]):
        if fig and fig.get("sale_rate") is not None:
            return {"sale_rate": fig["sale_rate"], "source": fig["source"], "source_label": fig["source_label"],
                    "scope": "region", "age_h": fig["age_h"], "credits": credits_for([fig["source"]])}
    return None
