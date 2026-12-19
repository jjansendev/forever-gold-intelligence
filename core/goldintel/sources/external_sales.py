"""Third-party AUCTION SALES figures (opt-in, off by default): TradeSkillMaster's measured sales, read from
Umbral Market (per Blizzard house) and from TSM's public region file. docs/EXTERNAL_SALES.md is the full story.

Why: Blizzard's API has no sales. Gold Intel infers "units sold a day" from listings that disappear, and cannot
tell a sale from a cancel or an expiry (69% of single-unit removals are ambiguous, docs/DEMAND_MODEL.md). TSM's
figures come from its users' recorded sales: a SAMPLE of the market (TSM users only), not a census, but sales,
not removals.

Sources (verified 2026-12-11):
  umbral  GET {UMBRAL_BASE}/houses?region=us -> sets[] {set, label, ruleset, houses {alliance, horde, neutral}: Blizzard
          house ids, listings, n_items, empty, updated, scanned (unix s)}, plus credit/home/attribution/terms.
          GET {UMBRAL_BASE}/items?region=us&set=A&faction=horde -> {fields: [...], rows: [[...]], item_url, ...}.
          Parsed by the `fields` list, never by position. sold_per_day is TSM's figure for THAT house; sale_rate and
          avg_sale are TSM REGION values; copper per unit. ~30,000 rows per house.
          Terms: free incl. commercial; visible "Data by Umbral Market" link wherever its data appears; item names
          link to its item page; a User-Agent naming the tool; at most one request per house per hour (whole-house
          calls); never re-published as our own feed.
  tsm     GET {TSM_BASE}/{region}/region/items.csv: itemId,name,marketValue,historical,avgSalePrice,saleRate,
          soldPerDay,updatedAt (names may contain commas). Region figures, refreshed daily: downloaded at most once a
          day, with If-None-Match / If-Modified-Since when the server sent validators. Optional realm file
          ({region}/realm/{slug}/items.csv) only when the setting tsm.realm_slug names one: never guessed.
          Terms: credit "Pricing data from TradeSkillMaster" with a link where shown; no selling / bulk
          republishing; as-is.

What happens to the figures: stored in external_sales (migration 22) on this computer only, never uploaded,
never written to the data repo, never in the addon data file (NEVER_PUBLISH; tests guard it). market/demand.py
attaches them to demand estimates and uses them as labelled evidence (demand.external, see EXTERNAL_* there);
market/expiry.py uses the region sale rate where your own auctions say nothing.

Everything runs on the ExternalSalesWorker thread: never on the import thread, never inside a request.
"""
from __future__ import annotations

import csv
import io
import logging
import math
import re
import threading
from datetime import datetime
from typing import Any

from ..db.repository import SQLiteRepository, now_ms
from .external_read import (_CACHE, CREDITS, DEMAND, MAX_AGE_DAYS, REALM_SLUG, REGIONS, SOURCE_LABEL, STAMP,  # noqa: F401
                            TSM, TSM_HOME, UMBRAL, UMBRAL_HOME, config, credits_for, credits_table, figures, house_area,
                            market_house, market_region, realm_area, region_sale_rate)
from .http import HttpClient, HttpError, RateLimited
from . import umbral_market

log = logging.getLogger("goldintel.external_sales")

UMBRAL_BASE = "https://umbralmarket.com/api/forever/v1"
TSM_BASE = "https://public-data.tradeskillmaster.com/forever"
PROJECT_URL = "https://github.com/jjansendev/forever-gold-intelligence"

# status (prefix "xsales." is volatile for services/prebuilt: a status write never invalidates a kept result)
STATE = "xsales.state"
FAILURES = "xsales.failures"
ATTR = {"umbral": "attribution.umbral", "tsm": "attribution.tsm"}

# Forever AH's hourly sync (forever_ah.install sets it): a hook, so this module never imports that one (import cycles)
EXTRA_SYNC: Any = None
NEVER_PUBLISH = ("external_sales", "umbral_item", "foreverah_item", "foreverah_deal", "auctionator_price")         # tables never sent anywhere (shared sales, data repo, addon file)


UMBRAL_HOUSE_EVERY_MS = 3_600_000           # terms: at most one request per house per hour
UMBRAL_INDEX_EVERY_MS = 300_000             # the /houses index (one small request per region): at most every 5 minutes,
                                            # so a new house scan is seen within about 5 minutes of Umbral publishing it
TSM_EVERY_MS = 24 * 3_600_000               # region figures change daily: at most one download a day
WORKER_EVERY_S = 300                        # every source below keeps its own limit (Umbral items hourly per house,
                                            # TSM daily, Forever AH hourly): a short tick only shortens the wait for new data
KEEP_DAYS = 35                              # like the other dailies (maintenance._tail_prune_rows)
MAX_BAD_ROW_SHARE = 0.10                    # more bad rows than this: the whole file is refused (a format change)
FAILURES_KEEP = 20

# value ranges a row must meet (copper per unit; 1e12 copper = 100 million gold)
MAX_COPPER = 10 ** 12
MAX_SOLD_PER_DAY = 10 ** 7
MAX_ITEM_ID = 10 ** 7
UMBRAL_REQUIRED = ("id", "sold_per_day", "sale_rate", "avg_sale", "mkt")
TSM_REQUIRED = ("itemId", "marketValue", "historical", "avgSalePrice", "saleRate", "soldPerDay", "updatedAt")
SETS = ("A", "B", "C", "D", "E")
FACTIONS = ("alliance", "horde", "neutral")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_lock = threading.Lock()


class Refused(ValueError):
    """A whole document was refused (structure or too many bad rows); nothing of it was stored."""


def user_agent() -> str:
    from ..version import app_version
    return f"GoldIntel/{app_version()} (+{PROJECT_URL})"


# ── settings ───────────────────────────────────────────────────────────────────────────────────────────────
def valid_slug(v: Any) -> bool:
    return v == "" or v is None or (isinstance(v, str) and bool(_SLUG_RE.match(v)))


def wanted_houses(repo: SQLiteRepository, now: int | None = None) -> list[tuple[str, int, str]]:
    """[(region, house id, market_id)] to fetch per house: your characters' houses (own_sync.own_markets) that map to
    a Blizzard house; with no characters yet, the house markets with daily prices in the last 3 days."""
    from .own_sync import own_markets
    out: dict[tuple[str, int], str] = {}
    try:
        mine = own_markets(repo)
    except Exception:  # noqa: BLE001
        mine = []
    for m in mine:
        h = market_house(repo, m)
        if h:
            out.setdefault(h, m)
    if not out:
        today = (now or now_ms()) // 86_400_000
        try:
            rows = repo.query("SELECT DISTINCT a.market_id FROM market_alias a WHERE a.source='blizzard' AND EXISTS "
                              "(SELECT 1 FROM price_daily p WHERE p.market_id=a.market_id AND p.day>=?)", (today - 3,))
        except Exception:  # noqa: BLE001
            rows = []
        for r in rows:
            h = market_house(repo, r["market_id"])
            if h:
                out.setdefault(h, r["market_id"])
    return [(reg, hid, m) for (reg, hid), m in sorted(out.items())]


# ── validation and parsing ─────────────────────────────────────────────────────────────────────────────────
def _number(v: Any, lo: float, hi: float) -> tuple[bool, float | None]:
    """(valid, value): None and "" are missing (valid, None); a bool, NaN, text or out-of-range value is invalid."""
    if v is None or v == "":
        return True, None
    if isinstance(v, bool):
        return False, None
    if isinstance(v, str):
        try:
            v = float(v.strip())
        except ValueError:
            return False, None
    if not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
        return False, None
    return True, float(v)


def _copper(v: Any) -> tuple[bool, int | None]:
    ok, x = _number(v, 0, MAX_COPPER)
    return ok, (int(round(x)) if x is not None else None)


def _item_id(v: Any) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v if 0 < v < MAX_ITEM_ID else None
    if isinstance(v, str) and v.strip().isdigit():
        n = int(v.strip())
        return n if 0 < n < MAX_ITEM_ID else None
    return None


def _figures(spd: Any, rate: Any, avg: Any, mv: Any, hist: Any) -> tuple | None:
    """(sold_per_day, sale_rate, avg_sale, market_value, historical) validated, or None when any is invalid."""
    ok1, s = _number(spd, 0, MAX_SOLD_PER_DAY)
    ok2, r = _number(rate, 0, 1)
    ok3, a = _copper(avg)
    ok4, m = _copper(mv)
    ok5, h = _copper(hist)
    if not (ok1 and ok2 and ok3 and ok4 and ok5):
        return None
    return (round(s, 4) if s is not None else None, round(r, 4) if r is not None else None, a, m, h)


def _report(total: int) -> dict:
    return {"rows": total, "stored": 0, "bad": 0, "variants_skipped": 0, "ambiguous_skipped": 0, "empty": 0,
            "bad_examples": []}


def _bad(rep: dict, why: str) -> None:
    rep["bad"] += 1
    if len(rep["bad_examples"]) < 5:
        rep["bad_examples"].append(why[:120])


def _check_share(rep: dict) -> None:
    if rep["rows"] and rep["bad"] / rep["rows"] > MAX_BAD_ROW_SHARE:
        raise Refused(f"{rep['bad']} of {rep['rows']} rows invalid (over {MAX_BAD_ROW_SHARE:.0%}): "
                      + "; ".join(rep["bad_examples"][:3]))


def _per_faction(v: Any, faction: str) -> Any:
    """Umbral gives some times per set and some per faction ({"alliance": ..., "horde": ..., "neutral": ...}, seen
    on the first live run): this house's own value, or missing."""
    return v.get(faction) if isinstance(v, dict) else v


def _when(v: Any) -> tuple[bool, float | None]:
    """(valid, unix seconds) from Umbral's updated / scanned. The live /houses was refused (0.26.0, first real run:
    "not unix seconds"), so besides unix seconds this accepts unix milliseconds and ISO-8601 text (with Z or an
    offset). Missing is valid (None); anything else, or a time before 2020 or after 2100, is invalid."""
    if v is None or v == "":
        return True, None
    if isinstance(v, bool):
        return False, None
    if isinstance(v, str) and not v.strip().replace(".", "", 1).isdigit():
        try:
            from datetime import datetime, timezone
            d = datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
            if d.tzinfo is None:
                d = d.replace(tzinfo=timezone.utc)
            sec = d.timestamp()
        except ValueError:
            return False, None
    else:
        ok, num = _number(v, 0, 1e14)
        if not ok or num is None:
            return ok, None
        sec = num / 1000 if num > 1e11 else num            # milliseconds
    return (True, sec) if 1_577_836_800 <= sec <= 4_102_444_800 else (False, None)


def parse_houses(doc: Any, region: str) -> dict[int, dict]:
    """Umbral's /houses index -> {Blizzard house id: {set, faction, label, ruleset, empty, updated_ms, scanned_ms}}.
    Refused (whole document) when it isn't the documented shape."""
    if not isinstance(doc, dict) or not isinstance(doc.get("sets"), list):
        raise Refused("houses: not an object with a sets list")
    out: dict[int, dict] = {}
    for s in doc["sets"]:
        if not isinstance(s, dict) or s.get("set") not in SETS or not isinstance(s.get("houses"), dict):
            raise Refused(f"houses: a set entry is not the documented shape ({str(s)[:80]})")
        for fac, hid in s["houses"].items():
            if fac not in FACTIONS:
                raise Refused(f"houses: unknown faction {fac!r}")
            if hid is None:
                continue
            h = _item_id(hid)
            if h is None:
                raise Refused(f"houses: house id {hid!r} is not a positive integer")
            okt, upd = _when(_per_faction(s.get("updated"), fac))
            oks, scn = _when(_per_faction(s.get("scanned"), fac))
            if not (okt and oks):
                raise Refused(f"houses: updated / scanned are not a time ({str(s.get('updated'))[:40]!r}, "
                              f"{str(s.get('scanned'))[:40]!r})")
            out[h] = {"set": s["set"], "faction": fac, "label": str(s.get("label") or "")[:60],
                      "ruleset": str(s.get("ruleset") or "")[:20] or None, "empty": bool(s.get("empty")),
                      "updated_ms": int(upd * 1000) if upd else None, "scanned_ms": int(scn * 1000) if scn else None,
                      "region": region}
    return out


def parse_umbral_items(doc: Any) -> tuple[dict[str, tuple], dict]:
    """Umbral's /items payload -> ({item_key: (sold_per_day, sale_rate, avg_sale, market_value, None)}, report).
    By field NAME. Only base items are kept (no suffix, one row of the id): Umbral's variant keys (bkey / sfx) are not
    mapped to Gold Intel's (`id|bz:...`, `id|sfx:N`), so a variant row is skipped and counted, never flattened into the
    base item. Refused: not the documented shape, a required field missing, or more than MAX_BAD_ROW_SHARE bad rows."""
    if not isinstance(doc, dict) or not isinstance(doc.get("fields"), list) or not isinstance(doc.get("rows"), list):
        raise Refused("items: not an object with fields and rows lists")
    fields = doc["fields"]
    if not all(isinstance(f, str) for f in fields) or len(set(fields)) != len(fields):
        raise Refused("items: fields are not distinct names")
    miss = [f for f in UMBRAL_REQUIRED if f not in fields]
    if miss:
        raise Refused(f"items: required field(s) missing: {', '.join(miss)}")
    ix = {f: i for i, f in enumerate(fields)}
    rep = _report(len(doc["rows"]))
    base: dict[int, list[tuple[Any, tuple]]] = {}
    for row in doc["rows"]:
        if not isinstance(row, list) or len(row) != len(fields):
            _bad(rep, "a row is not a list of len(fields) values")
            continue
        iid = _item_id(row[ix["id"]])
        if iid is None:
            _bad(rep, f"item id {row[ix['id']]!r} is not a positive integer")
            continue
        sfx = row[ix["sfx"]] if "sfx" in ix else None
        if sfx not in (None, "", 0, "0"):
            rep["variants_skipped"] += 1
            continue
        fig = _figures(row[ix["sold_per_day"]], row[ix["sale_rate"]], row[ix["avg_sale"]], row[ix["mkt"]], None)
        if fig is None:
            _bad(rep, f"item {iid}: a value is out of range or not a number")
            continue
        bkey = row[ix["bkey"]] if "bkey" in ix else None
        base.setdefault(iid, []).append((bkey, fig))
    _check_share(rep)
    out: dict[str, tuple] = {}
    for iid, cands in base.items():
        if len(cands) > 1:                     # several suffix-less rows of one id: only the plain key is the base
            plain = [c for c in cands if c[0] in (None, "", iid, str(iid))]
            if len(plain) != 1:
                rep["ambiguous_skipped"] += len(cands)
                continue
            cands = plain
        fig = cands[0][1]
        if fig[0] is None and fig[1] is None and fig[2] is None:
            rep["empty"] += 1                  # no sales figure at all: nothing to keep
            continue
        out[str(iid)] = fig
    rep["stored"] = len(out)
    return out, rep


def _iso_ms(v: str) -> int | None:
    try:
        dt = datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None
    if dt.tzinfo is None:
        return None
    return int(dt.timestamp() * 1000)


def parse_tsm_csv(text: str) -> tuple[dict[str, tuple], dict, int]:
    """TSM's items.csv -> ({item_key: (sold_per_day, sale_rate, avg_sale, market_value, historical)}, report,
    updated_at ms: the newest updatedAt). By header NAME (csv module: names may hold commas). Ids that are not plain
    item ids (TSM item strings with ':') are skipped and counted as variants. Refused: header without a required
    column, no parsable updatedAt, or more than MAX_BAD_ROW_SHARE bad rows."""
    rd = csv.reader(io.StringIO(text))
    try:
        header = [h.strip().lstrip("﻿") for h in next(rd)]
    except StopIteration:
        raise Refused("csv: empty file") from None
    miss = [f for f in TSM_REQUIRED if f not in header]
    if miss:
        raise Refused(f"csv: required column(s) missing: {', '.join(miss)}")
    ix = {f: i for i, f in enumerate(header)}
    rows = [r for r in rd if r]
    rep = _report(len(rows))
    out: dict[str, tuple] = {}
    newest = None
    for r in rows:
        if len(r) != len(header):
            _bad(rep, f"a row has {len(r)} values, the header {len(header)}")
            continue
        raw_id = r[ix["itemId"]].strip()
        if ":" in raw_id:
            rep["variants_skipped"] += 1
            continue
        iid = _item_id(raw_id)
        if iid is None:
            _bad(rep, f"item id {raw_id[:20]!r} is not a positive integer")
            continue
        at = _iso_ms(r[ix["updatedAt"]])
        if at is None:
            _bad(rep, f"item {iid}: updatedAt is not an ISO time with a zone")
            continue
        fig = _figures(r[ix["soldPerDay"]], r[ix["saleRate"]], r[ix["avgSalePrice"]], r[ix["marketValue"]],
                       r[ix["historical"]])
        if fig is None:
            _bad(rep, f"item {iid}: a value is out of range or not a number")
            continue
        if str(iid) in out:
            _bad(rep, f"item {iid} appears twice")
            continue
        newest = at if newest is None else max(newest, at)
        if fig[0] is None and fig[1] is None and fig[2] is None:
            rep["empty"] += 1
            continue
        out[str(iid)] = fig
    _check_share(rep)
    if newest is None:
        raise Refused("csv: no row with a usable updatedAt")
    rep["stored"] = len(out)
    return out, rep, newest


# ── storage ────────────────────────────────────────────────────────────────────────────────────────────────
def store(repo: SQLiteRepository, source: str, scope: str, area: str, rows: dict[str, tuple], updated_at: int,
          fetched_at: int) -> int:
    """Upsert one document's rows under the UTC day of `updated_at` (the newest fetch of a day replaces the earlier
    one) in one transaction; bumps STAMP. Returns rows written."""
    day = updated_at // 86_400_000
    c = repo.conn
    if c.in_transaction:
        c.commit()
    c.execute("BEGIN IMMEDIATE")
    try:
        c.executemany(
            """INSERT INTO external_sales (source, scope, area, item_key, day, sold_per_day, sale_rate, avg_sale_copper,
                                           market_value, historical, source_updated_at, fetched_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(source, scope, area, item_key, day) DO UPDATE SET sold_per_day=excluded.sold_per_day,
                 sale_rate=excluded.sale_rate, avg_sale_copper=excluded.avg_sale_copper,
                 market_value=excluded.market_value, historical=excluded.historical,
                 source_updated_at=excluded.source_updated_at, fetched_at=excluded.fetched_at""",
            [(source, scope, area, k, day, *v, updated_at, fetched_at) for k, v in rows.items()])
        c.execute("INSERT INTO user_setting (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (STAMP, str(fetched_at)))
        c.commit()
    except BaseException:
        c.rollback()
        raise
    _CACHE.clear()
    # results memoised in this process and the API's page cache were built on the previous figures: the registered
    # hooks (workers.MEMO_CHANGED: services' settings-epoch bump; workers.CACHE_CHANGED: App._cache_epoch) drop them,
    # as a saved setting does (0.26.0 review H7/M3: a registry, so this module does not import services)
    try:
        from ..workers import inputs_changed
        inputs_changed()
    except Exception as e:  # noqa: BLE001 - a stale memo is the worst case; the import itself succeeded
        log.warning("external sales: memo not refreshed after import: %s", e)
    return len(rows)


def prune(repo: SQLiteRepository, today: int) -> None:
    """Retention: KEEP_DAYS days (maintenance calls it; an older database without the table is skipped)."""
    try:
        repo.conn.execute("DELETE FROM external_sales WHERE day < ?", (today - KEEP_DAYS,))
    except Exception as e:  # noqa: BLE001
        log.debug("external sales: prune skipped: %s", e)


# ── state and failures (Data health) ───────────────────────────────────────────────────────────────────────
def _state(repo: SQLiteRepository) -> dict:
    st = repo.get_setting(STATE, None)
    st = st if isinstance(st, dict) else {}
    st.setdefault("umbral", {}).setdefault("houses", {})
    st.setdefault("tsm", {}).setdefault("files", {})
    return st


def _fail(repo: SQLiteRepository, source: str, what: str, cls: str, msg: str, now: int) -> dict:
    f = {"source": source, "what": what, "cls": cls, "error": str(msg)[:300], "at": now}
    lst = repo.get_setting(FAILURES, None) or []
    lst = [x for x in lst if isinstance(x, dict)][-(FAILURES_KEEP - 1):] + [f]
    repo.set_setting(FAILURES, lst)
    log.warning("external sales: %s %s failed (%s): %s", source, what, cls, str(msg)[:200])
    return f


def _cls(e: Exception) -> str:
    if isinstance(e, RateLimited):
        return "rate_limited"
    if isinstance(e, Refused):
        return "refused"
    if isinstance(e, HttpError):
        return f"http_{e.status}"
    if isinstance(e, ValueError):
        return "unreadable"
    return "network"


# ── fetchers ───────────────────────────────────────────────────────────────────────────────────────────────
def _headers(extra: dict | None = None) -> dict[str, str]:
    return {"User-Agent": user_agent(), **(extra or {})}


def _save_attribution(repo: SQLiteRepository, source: str, doc: dict, now: int) -> None:
    """The source's own credit/attribution/terms text, as it sent it (shown beside our fixed credit)."""
    keep = {k: str(doc[k])[:500] for k in ("credit", "home", "attribution", "terms", "item_url")
            if isinstance(doc.get(k), (str, int, float)) and doc.get(k) not in ("", None)}
    if keep:
        repo.set_setting(ATTR[source], {**keep, "at": now})


def sync_umbral(repo: SQLiteRepository, http: HttpClient, now: int, force: bool = False) -> dict:
    """One cycle: the /houses index per region (at most every 5 min), then each wanted house whose data moved on
    and that was not fetched in the last hour (the terms' limit, even when forced)."""
    st = _state(repo)
    us = st["umbral"]
    if (us.get("blocked_until") or 0) > now:
        return {"state": "rate_limited", "until": us["blocked_until"]}
    want = wanted_houses(repo, now)
    if not want:
        us.update(last_run=now, message="no house of yours maps to a Blizzard house yet")
        repo.set_setting(STATE, st)
        return {"state": "no_houses"}
    done: dict[str, Any] = {"fetched": [], "skipped": [], "failed": []}
    index: dict[str, dict[int, dict]] = {}
    try:
        for region in sorted({w[0] for w in want}):
            cached = us.get("index", {}).get(region)
            if not force and cached and now - cached.get("at", 0) < UMBRAL_INDEX_EVERY_MS:
                index[region] = {int(k): v for k, v in cached["houses"].items()}
                continue
            try:
                doc = http.get_json(f"{UMBRAL_BASE}/houses", {"region": region}, _headers())
                index[region] = parse_houses(doc, region)
                _save_attribution(repo, "umbral", doc, now)
                us.setdefault("index", {})[region] = {"at": now, "houses": {str(k): v for k, v in index[region].items()}}
            except RateLimited:
                raise
            except Exception as e:  # noqa: BLE001 - one region's index failing never stops the others
                done["failed"].append(_fail(repo, "umbral", f"houses?region={region}", _cls(e), str(e), now))
        for region, hid, market_id in want:
            area = house_area(region, hid)
            h = (index.get(region) or {}).get(hid)
            hs = us["houses"].setdefault(area, {})
            hs["market_id"] = market_id
            if h is None:
                hs.update(status="not_listed", checked_at=now)
                done["skipped"].append({"area": area, "why": "Umbral does not list this house"})
                continue
            if h["empty"]:
                hs.update(status="empty", checked_at=now, set=h["set"], faction=h["faction"])
                done["skipped"].append({"area": area, "why": "Umbral lists no auctions for this house"})
                continue
            if now - (hs.get("fetched_at") or 0) < UMBRAL_HOUSE_EVERY_MS:
                done["skipped"].append({"area": area, "why": "fetched within the hour (terms: one request per house an hour)"})
                continue
            src_at = h.get("scanned_ms") or h.get("updated_ms")
            if not force and hs.get("source_updated_at") and src_at == hs["source_updated_at"] and hs.get("status") == "ok":
                done["skipped"].append({"area": area, "why": "no new data at Umbral since the last download"})
                continue
            hs["fetched_at"] = now                 # counted as a request whatever happens next
            try:
                doc = http.get_json(f"{UMBRAL_BASE}/items",
                                    {"region": region, "set": h["set"], "faction": h["faction"]}, _headers())
                rows, rep = parse_umbral_items(doc)
                if src_at is None:
                    raise Refused("the /houses index gave no updated/scanned time for this house")
                n = store(repo, "umbral", "house", area, rows, int(src_at), now)
                _save_attribution(repo, "umbral", doc, now)
                try:                                   # the same download is also the Umbral Market page's list
                    hs["list"] = umbral_market.store_list(repo, doc, market_id, int(src_at), now)
                except Exception as e:  # noqa: BLE001 - recorded; the sales figures above are kept
                    hs["list"] = {"error": str(e)[:300]}
                if umbral_market.is_on(repo):          # the same download is also the house's price snapshot
                    try:
                        hs["market"] = umbral_market.import_house(repo, doc, market_id, int(src_at), now)
                        done.setdefault("imported", []).append({"area": area, **{k: hs["market"].get(k) for k in
                                                                                 ("batch_id", "accepted", "rejected")}})
                    except Exception as e:  # noqa: BLE001 - recorded; the sales figures above are kept
                        hs["market"] = {"error": str(e)[:300]}
                        done["failed"].append(_fail(repo, "umbral", f"{area} prices", _cls(e), str(e), now))
                hs.update(status="ok", ok_at=now, source_updated_at=src_at, blizzard_updated_at=h.get("updated_ms"),
                          set=h["set"], faction=h["faction"], stored=n, report=rep, error=None)
                done["fetched"].append({"area": area, "stored": n, "bad": rep["bad"]})
            except RateLimited:
                raise
            except Exception as e:  # noqa: BLE001 - a house's failure is recorded; the others go on
                hs.update(status="failed", error=str(e)[:300], cls=_cls(e))
                done["failed"].append(_fail(repo, "umbral", area, _cls(e), str(e), now))
    except RateLimited as e:
        us["blocked_until"] = now + int(max(60.0, e.retry_after_s) * 1000)
        done["failed"].append(_fail(repo, "umbral", "rate limit", "rate_limited",
                                    f"429: retrying after {int(e.retry_after_s)} s", now))
        done["state"] = "rate_limited"
    if umbral_market.is_on(repo) and done.get("state") != "rate_limited":
        try:
            done["history"] = sync_umbral_history(repo, http, now, want, index, us)
        except RateLimited as e:
            us["blocked_until"] = now + int(max(60.0, e.retry_after_s) * 1000)
            done["state"] = "rate_limited"
    us["last_run"] = now
    us["message"] = None
    repo.set_setting(STATE, st)
    done.setdefault("state", "failed" if done["failed"] and not done["fetched"] else "ok")
    return done


def sync_umbral_history(repo: SQLiteRepository, http: HttpClient, now: int, want: list, index: dict, us: dict) -> dict:
    """Umbral's daily history of each wanted house (/history?house=, up to 90 days), into external_daily. One request
    per house, at most every umbral_market.HISTORY_EVERY_MS (well inside the terms' one an hour)."""
    out: dict[str, Any] = {"fetched": [], "failed": []}
    for region, hid, market_id in want:
        area = house_area(region, hid)
        h = (index.get(region) or {}).get(hid)
        hs = us["houses"].setdefault(area, {})
        if h is None or h["empty"] or now - (hs.get("history_at") or 0) < umbral_market.HISTORY_EVERY_MS:
            continue
        hs["history_at"] = now                         # counted as a request whatever happens next
        try:
            doc = http.get_json(f"{UMBRAL_BASE}/history", {"region": region, "house": hid}, _headers())
            points, rep = umbral_market.parse_history(doc)
            n = umbral_market.store_history(repo, market_id, points, now)
            hs["history"] = {"ok_at": now, "points": n, "report": rep}
            out["fetched"].append({"area": area, "points": n})
        except RateLimited:
            raise
        except Exception as e:  # noqa: BLE001
            hs["history"] = {"error": str(e)[:300]}
            out["failed"].append(_fail(repo, "umbral", f"{area} history", _cls(e), str(e), now))
    return out


def _tsm_files(repo: SQLiteRepository, slug: str, now: int | None = None) -> list[tuple[str, str, str, str]]:
    """[(scope, area, url, region)]: the region file of each region your houses are in, plus the realm file when
    tsm.realm_slug names one."""
    regions = sorted({w[0] for w in wanted_houses(repo, now)})
    if not regions:
        try:
            regions = sorted({r["region"] for r in repo.query("SELECT DISTINCT region FROM market")
                              if r["region"] in REGIONS})
        except Exception:  # noqa: BLE001
            regions = []
    out = []
    for reg in regions:
        out.append(("region", reg, f"{TSM_BASE}/{reg}/region/items.csv", reg))
        if slug and valid_slug(slug):
            out.append(("realm", realm_area(reg, slug), f"{TSM_BASE}/{reg}/realm/{slug}/items.csv", reg))
    return out


def sync_tsm(repo: SQLiteRepository, http: HttpClient, now: int, force: bool = False) -> dict:
    """TSM's public files: each at most once a day (forced or not), conditional when the server sent validators."""
    st = _state(repo)
    ts = st["tsm"]
    if (ts.get("blocked_until") or 0) > now:
        return {"state": "rate_limited", "until": ts["blocked_until"]}
    done: dict[str, Any] = {"fetched": [], "skipped": [], "failed": []}
    slug = config(repo)["slug"]
    for scope, area, url, _reg in _tsm_files(repo, slug, now):
        fs = ts["files"].setdefault(area, {"scope": scope})
        if now - (fs.get("fetched_at") or 0) < TSM_EVERY_MS:
            done["skipped"].append({"area": area, "why": "downloaded within the day (TSM updates daily)"})
            continue
        fs["fetched_at"] = now
        hdr = {}
        if fs.get("etag"):
            hdr["If-None-Match"] = fs["etag"]
        if fs.get("last_modified"):
            hdr["If-Modified-Since"] = fs["last_modified"]
        try:
            r = http.get(url, None, _headers(hdr))
            text = r.body.decode("utf-8-sig")
            rows, rep, updated = parse_tsm_csv(text)
            n = store(repo, "tsm", scope, area, rows, updated, now)
            repo.set_setting(ATTR["tsm"], {"credit": CREDITS["tsm"]["text"], "home": TSM_HOME, "at": now})
            fs.update(status="ok", ok_at=now, source_updated_at=updated, stored=n, report=rep, error=None,
                      etag=r.headers.get("etag"), last_modified=r.headers.get("last-modified"))
            done["fetched"].append({"area": area, "stored": n, "bad": rep["bad"]})
        except RateLimited as e:
            ts["blocked_until"] = now + int(max(60.0, e.retry_after_s) * 1000)
            fs.update(status="failed", cls="rate_limited", error="429")
            done["failed"].append(_fail(repo, "tsm", area, "rate_limited", f"429: retrying after {int(e.retry_after_s)} s", now))
            break
        except HttpError as e:
            if e.status == 304:
                fs.update(status="ok", ok_at=now, not_modified_at=now, error=None)
                done["skipped"].append({"area": area, "why": "not modified since the last download"})
                continue
            fs.update(status="failed", error=str(e)[:300], cls=_cls(e))
            done["failed"].append(_fail(repo, "tsm", area, _cls(e), str(e), now))
        except Exception as e:  # noqa: BLE001 - a refused / unreadable file is recorded; nothing of it is stored
            fs.update(status="failed", error=str(e)[:300], cls=_cls(e))
            done["failed"].append(_fail(repo, "tsm", area, _cls(e), str(e), now))
    ts["last_run"] = now
    repo.set_setting(STATE, st)
    done["state"] = "failed" if done["failed"] and not done["fetched"] else "ok"
    return done


def run_once(repo: SQLiteRepository, http: HttpClient | None = None, now: int | None = None,
             force: bool = False) -> dict:
    """One worker cycle. A source that is off makes no request at all."""
    now = now or now_ms()
    cfg = config(repo)
    out: dict[str, Any] = {"umbral": {"state": "off"}, "tsm": {"state": "off"}, "foreverah": {"state": "off"}}
    if EXTRA_SYNC is not None:
        # Forever AH (a second source, sources/forever_ah.py, installed by workers/start): its own pace (one request
        # a second) and its own hourly limit per house; it answers {"state": "off"} without a request when off
        with _lock:
            try:
                out["foreverah"] = EXTRA_SYNC(repo, http, now, force)
            except Exception as e:  # noqa: BLE001 - one source failing never stops the others
                out["foreverah"] = {"state": "error", "error": str(e)[:200]}
    if not cfg["any"]:
        return out
    # retries=0 (0.26.0 review M4): one attempt per request. A 429 sets blocked_until and an error is recorded; the
    # per-house hourly limit is the retry, so a house is never asked twice within the hour (Umbral's terms)
    http = http or HttpClient(timeout=90, retries=0, max_wait_s=30)
    with _lock:
        if cfg["umbral"]:
            out["umbral"] = sync_umbral(repo, http, now, force)
        if cfg["tsm"]:
            out["tsm"] = sync_tsm(repo, http, now, force)
    return out


class ExternalSalesWorker:
    """A 5-minute cycle on its own thread (workers/start.py); each source keeps its own limits. Settings changes wake it
    (trigger)."""

    def __init__(self, db_path: str, every_s: float = WORKER_EVERY_S, first_delay_s: float = 120) -> None:
        self.db_path, self.every_s, self.first_delay_s = db_path, every_s, first_delay_s
        self._wake = threading.Event()
        self._force = False

    def trigger(self) -> None:
        self._force = True
        self._wake.set()

    def start(self) -> threading.Thread:
        from .. import supervisor

        def once() -> None:
            repo = SQLiteRepository(self.db_path)
            try:
                force, self._force = self._force, False
                r = run_once(repo, force=force)
                if any(r[k].get("state") != "off" for k in ("umbral", "tsm", "foreverah")):
                    log.info("external sales: umbral %s, tsm %s, forever ah %s", r["umbral"].get("state"),
                             r["tsm"].get("state"), r["foreverah"].get("state"))
            finally:
                repo.close()

        def loop(w: "supervisor.Worker") -> None:
            self._wake.wait(self.first_delay_s)
            while True:
                self._wake.clear()
                w.run(once)
                w.sleep(self.every_s, self._wake)

        return supervisor.spawn("external_sales", loop)


def item_link(repo: SQLiteRepository, item_id: int) -> str | None:
    """Umbral's item page for an item (terms: link item names there), from the item_url pattern it sent."""
    a = repo.get_setting(ATTR["umbral"], None) or {}
    pat = a.get("item_url") if isinstance(a, dict) else None
    if not isinstance(pat, str) or not pat.startswith("https://"):
        return None
    for ph in ("{id}", "{item}", "{itemId}", "{item_id}", ":id"):
        if ph in pat:
            return pat.replace(ph, str(int(item_id)))
    return None


# ── API payloads (item_view and check, which read demand estimates: sources/external_sales_view.py) ───────────────────────────────────────────────────────────────────────────────────────
TERMS = {
    "umbral": ("Free to use, including commercially. Gold Intel shows \"Data by Umbral Market\" with a link wherever "
               "its numbers appear, links item names to its item pages, names itself in the User-Agent, asks at most "
               "once an hour per house, and never re-publishes the data."),
    "tsm": ("Commercial use allowed. Gold Intel credits \"Pricing data from TradeSkillMaster\" with a link where the "
            "numbers appear, downloads the region file at most once a day, and never sells or re-publishes it. "
            "Provided as-is and may stop at any time."),
}


def status(repo: SQLiteRepository, now: int | None = None) -> dict:
    """Settings / Data health: per source, enabled, last fetch, rows, failures, credits and terms."""
    now = now or now_ms()
    cfg = config(repo)
    st = _state(repo)
    try:
        counts = {(r["source"], r["scope"]): (r["n"], r["t"]) for r in repo.query(
            "SELECT source, scope, COUNT(*) n, MAX(fetched_at) t FROM external_sales GROUP BY source, scope")}
    except Exception:  # noqa: BLE001 - before migration 22
        counts = {}
    fails = [f for f in (repo.get_setting(FAILURES, None) or []) if isinstance(f, dict)]
    out: dict[str, Any] = {"sources": {}, "demand_external": cfg["demand"], "demand_external_setting": cfg["demand_setting"],
                           "realm_slug": cfg["slug"], "stays_local": True,
                           # the keyed credit table {umbral: {text, url}, tsm: {text, url}} the dashboard reads for
                           # payloads that cannot carry credits (the bare-list /api/items; 0.26.0 review H5), always
                           # both providers; `credits_enabled`: the list of the sources that are on; `credits_table`:
                           # the same per source and per demand_external kind
                           "credits": {s: dict(CREDITS[s]) for s in ("umbral", "tsm")},
                           "credits_enabled": credits_for([s for s in ("umbral", "tsm") if cfg[s]]),
                           "credits_table": credits_table(),
                           "failures": fails[-10:], "checked_at": now}
    for s in ("umbral", "tsm"):
        sst = st[s]
        parts = sst.get("houses" if s == "umbral" else "files") or {}
        last_ok = max([p.get("ok_at") or 0 for p in parts.values()] or [0]) or None
        rows = sum(n for (src, _sc), (n, _t) in counts.items() if src == s)
        failing = [a for a, p in parts.items() if p.get("status") == "failed"]
        state = ("off" if not cfg[s] else "rate_limited" if (sst.get("blocked_until") or 0) > now
                 else "failing" if failing and not last_ok else "degraded" if failing
                 else "never" if not last_ok else "ok")
        out["sources"][s] = {
            "enabled": cfg[s], "state": state, "label": SOURCE_LABEL[s], "last_run": sst.get("last_run"),
            "last_ok": last_ok, "age_h": round((now - last_ok) / 3_600_000, 1) if last_ok else None,
            "rows": rows, "parts": {a: {k: v for k, v in p.items() if k not in ("etag", "last_modified")}
                                    for a, p in parts.items()},
            "failing": failing, "blocked_until": sst.get("blocked_until"), "message": sst.get("message"),
            "credit": CREDITS[s], "attribution": repo.get_setting(ATTR[s], None), "terms": TERMS[s],
            "cadence": ("index checked every 5 minutes; each house you trade on downloaded as soon as Umbral has new data, "
                         "at most once an hour per house (its terms)"
                        if s == "umbral" else "daily (the region file; the realm file too when tsm.realm_slug is set)"),
            "scope": ("sold per day: per house; sale rate and average sale price: region" if s == "umbral"
                      else "region (realm when a realm slug is set)")}
    return out


def health_section(repo: SQLiteRepository, now: int) -> dict:
    """The Data health block (sources/pipeline_health.health): off / ok / degraded / failing per source, with the
    reasons. Turned-off sources are 'off', never 'healthy'."""
    s = status(repo, now)
    reasons = []
    worst = "off"
    rank = {"off": 0, "ok": 1, "never": 2, "degraded": 3, "rate_limited": 3, "failing": 4}
    for name, v in s["sources"].items():
        if not v["enabled"]:
            continue
        if rank[v["state"]] > rank[worst]:
            worst = v["state"]
        if v["state"] == "never":
            reasons.append(f"{v['label']}: not downloaded yet")
        elif v["state"] in ("degraded", "failing"):
            reasons.append(f"{v['label']}: {len(v['failing'])} download(s) failing ({', '.join(v['failing'][:3])})")
        elif v["state"] == "rate_limited":
            reasons.append(f"{v['label']}: rate limited, waiting")
        elif v["age_h"] is not None and v["age_h"] > (3 if name == "umbral" else 48):
            reasons.append(f"{v['label']}: last good download {v['age_h']:.0f} h ago")
            worst = "degraded" if rank[worst] < 3 else worst
    return {"status": {"ok": "healthy", "never": "unknown", "rate_limited": "degraded"}.get(worst, worst),
            "reasons": reasons, "sources": {k: {x: v[x] for x in ("enabled", "state", "last_ok", "age_h", "rows",
                                                                  "failing")}
                                            for k, v in s["sources"].items()},
            "failures": s["failures"], "credits": s["credits_enabled"]}
