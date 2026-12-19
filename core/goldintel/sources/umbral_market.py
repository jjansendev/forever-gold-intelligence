"""Umbral Market as THE market price source (0.27, opt-in: setting market.source = "umbral").

Why: storing every Blizzard listing of every hourly scan made the database tens of millions of rows; Umbral Market
already publishes, per house and hour, each item's lowest buyout, market value, median, units and auction count
(https://umbralmarket.com/forever/developers.txt, read 2026-12-13). In this mode Gold Intel downloads no Blizzard
snapshots and keeps no listings of its own: one summary row set per house, the newest KEEP_BATCHES of them.

WHAT A SUMMARY IS, AND WHAT IS MODELLED. Umbral gives five numbers per item, not listings:
    minp  lowest buyout (observed)          qty  units listed (observed)        n  auctions (observed)
    mkt   average price of the cheapest 15% of units (calculated by Umbral from the listings)
    med   median unit price (calculated by Umbral)
Gold Intel's own market value is the same thing as mkt (stats.snapshot_stats, floor_fraction 0.15). So each item is
stored as at most three price levels that reproduce those five numbers through the existing pipeline:
    1 unit at minp;  the rest of the cheapest 15% at the price that makes their average mkt;  all other units at med.
Exact: the floor, the cost of the cheapest 15% of units, the units and auctions listed, the median. MODELLED: how
prices are spread inside those two bands. Buying within the cheapest 15% is priced at or above its true cost (a
cautious bound); between 15% and half the units likewise; beyond half the units the median understates the cost.
Rows carry source 'umbral', and every page that shows them says depth is modelled (DEPTH_NOTE).

Not available in this mode (they need real listings of consecutive scans): sales inferred from disappearing
auctions, supply flow, hour-of-day patterns, scan-based calibration, matching your own auctions to scans, missed-deal
replay. Sell speed comes from TradeSkillMaster's figures relayed by Umbral (sources/external_sales.py), labelled.

Terms kept: whole-house requests only, at most one per house per hour (the same request external_sales makes), a
User-Agent naming the tool, "Data by Umbral Market" wherever these prices show (the dashboard header; in game the
addon prints the credit from the data file's `src`), item names linked to Umbral's item page, and nothing derived from
this source is published: not to the data repo or the shared-sales service (publishable() below; tests guard it).
The in-game data file is this computer's own game folder, read only by your own addon: it carries these prices by
the owner's decision (2026-12-13), with the credit; umbral.addon_file = false keeps them out.
"""
from __future__ import annotations

import json
import logging
import math
from typing import Any

from ..db.repository import SQLiteRepository
from ..market.history import STALE_AFTER_MS
from ..ingest.parsers import ParseError
from ..models import ObservationIn, ParsedBatch, Rejection

log = logging.getLogger("goldintel.umbral_market")

SOURCE = "umbral"
SETTING = "market.source"                    # "blizzard" (default) | "umbral"
ADDON_FILE = "umbral.addon_file"             # default true: the game file carries these prices WITH the credit the
#                                              addon prints (datafile out["src"]); false keeps them out of the file
KEEP_BATCHES = 4                             # newest summary snapshots kept per market: 4, because confidence's sample
#                                              factor needs 4 snapshots in 24 h to reach 1.0 (market/history.confidence)
FLOOR_FRACTION = 0.15                        # Umbral's mkt and Gold Intel's market value: cheapest 15% of units
HISTORY_EVERY_MS = 6 * 3_600_000             # daily values change once a day: every 6 h is plenty (terms allow 1/h)
DEPTH_NOTE = ("summary from Umbral Market: the lowest price, units listed and market value are theirs; how prices "
              "are spread above the floor is modelled, not observed")
MAX_COPPER = 10 ** 12


def is_on(repo: SQLiteRepository) -> bool:
    try:
        return repo.get_setting(SETTING, "blizzard") == SOURCE
    except Exception:  # noqa: BLE001 - no settings table yet
        return False


def publishable(sources: str | None) -> bool:
    """False for any row built from Umbral's data: such rows never leave this computer and never enter the addon
    data file."""
    return SOURCE not in {s.strip() for s in (sources or "").split(",")}


def _pos_int(v: Any, hi: int = MAX_COPPER) -> int | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    n = int(round(v))
    return n if 0 < n <= hi else None


def summary_book(minp: int, mkt: int | None, med: int | None, qty: int, n: int) -> list[tuple[int, int, int, str]]:
    """[(units, unit price, auctions, band)] reproducing Umbral's five numbers (module docstring). Bands: 'floor',
    'low15', 'rest'. Returns [] when the numbers contradict each other (the row is then rejected, not repaired)."""
    if qty < 1 or n < 1 or n > qty or minp < 1:
        return []
    if mkt is not None and mkt < minp:
        return []
    if n == 1 or qty == 1 or mkt is None:
        # one auction has one unit price; with no market value only the floor is known
        return [(qty if n == 1 else 1, minp, 1, "floor")]
    k = max(1, math.ceil(qty * FLOOR_FRACTION))
    out = [(1, minp, 1, "floor")]
    low = 0
    r = minp
    if k >= 2:
        r = max(minp, round((mkt * k - minp) / (k - 1)))
        low = k - 1
    rest = qty - 1 - low
    top = max(med or 0, r, mkt) if med is not None else None
    left = n - 1                                   # auctions not yet assigned
    if low and rest > 0 and top is not None and left >= 2:
        a = max(1, min(left - 1, round(left * low / (low + rest))))
        out += [(low, r, a, "low15"), (rest, top, left - a, "rest")]
    elif low and (rest <= 0 or top is None or left < 2):
        out.append((low, r, max(1, left), "low15"))    # the upper band is unknown (no median) or has no auction left
    elif rest > 0 and top is not None:
        out.append((rest, top, max(1, left), "rest"))
    return out


def normalise(doc: Any) -> tuple[bytes, dict]:
    """Umbral's /items document -> (our own compact JSON for the import, report). By field NAME. Base items only:
    a variant row (suffix / bonus key) is skipped and counted, as in external_sales.parse_umbral_items."""
    if not isinstance(doc, dict) or not isinstance(doc.get("fields"), list) or not isinstance(doc.get("rows"), list):
        raise ParseError("umbral items: not an object with fields and rows lists")
    fields = doc["fields"]
    need = ("id", "minp", "mkt", "qty", "n")
    miss = [f for f in need if f not in fields]
    if miss:
        raise ParseError(f"umbral items: required field(s) missing: {', '.join(miss)}")
    ix = {f: i for i, f in enumerate(fields)}
    rep = {"rows": len(doc["rows"]), "kept": 0, "variants_skipped": 0, "bad": 0, "no_buyout": 0, "ambiguous": 0}
    seen: dict[int, list] = {}
    for row in doc["rows"]:
        if not isinstance(row, list) or len(row) != len(fields):
            rep["bad"] += 1
            continue
        iid = _pos_int(row[ix["id"]], 10 ** 7)
        if iid is None:
            rep["bad"] += 1
            continue
        if ("sfx" in ix and row[ix["sfx"]] not in (None, "", 0, "0")) or \
                ("bkey" in ix and row[ix["bkey"]] not in (None, "", iid, str(iid))):
            rep["variants_skipped"] += 1
            continue
        minp, qty, n = _pos_int(row[ix["minp"]]), _pos_int(row[ix["qty"]], 10 ** 9), _pos_int(row[ix["n"]], 10 ** 9)
        if minp is None or qty is None or n is None:
            rep["no_buyout"] += 1                      # nothing buyable listed: no row (unknown, never zero)
            continue
        mkt = _pos_int(row[ix["mkt"]])
        med = _pos_int(row[ix["med"]]) if "med" in ix else None
        seen.setdefault(iid, []).append([iid, minp, mkt, med, qty, n])
    rows = []
    for iid, cands in sorted(seen.items()):
        if len(cands) != 1:
            rep["ambiguous"] += len(cands)             # several plain rows of one id: which is the base is a guess
            continue
        rows.append(cands[0])
    rep["kept"] = len(rows)
    if rep["rows"] and rep["bad"] > 0.10 * rep["rows"]:
        raise ParseError(f"umbral items: {rep['bad']} of {rep['rows']} rows malformed: refused (a format change?)")
    return json.dumps({"format": "umbral-summary-1", "rows": rows}, separators=(",", ":")).encode(), rep


def parse_summary(raw: bytes) -> ParsedBatch:
    """ingest PARSERS['umbral']: our normalised document -> observations (summary_book per item)."""
    try:
        doc = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as e:
        raise ParseError(f"umbral summary: not JSON ({e})") from e
    if not isinstance(doc, dict) or doc.get("format") != "umbral-summary-1" or not isinstance(doc.get("rows"), list):
        raise ParseError("umbral summary: not an umbral-summary-1 document")
    out = ParsedBatch(complete=True)
    for i, r in enumerate(doc["rows"]):
        try:
            iid, minp, mkt, med, qty, n = r
            book = summary_book(int(minp), None if mkt is None else int(mkt), None if med is None else int(med),
                                int(qty), int(n))
            if not book:
                raise ValueError("lowest price, market value, units and auctions contradict each other")
        except (ValueError, TypeError) as e:
            out.rejections.append(Rejection(f"row{i}", str(e)))
            continue
        for units, unit, auctions, band in book:
            out.observations.append(ObservationIn(item_id=int(iid), quantity=units, unit_buyout=unit,
                                                  auction_ref=f"umbral:{iid}:{band}", listing_count=auctions))
    return out


# The import itself needs the ingest and rollup services, which import the source modules: it lives in
# workers/umbral_import.py and registers here at start (workers/start.py), so this module stays import-cycle free.
IMPORTER: list = []


def import_house(repo: SQLiteRepository, doc: Any, market_id: str, observed_at: int, now: int) -> dict:
    """Store one house's summary snapshot (workers/umbral_import.import_house)."""
    if not IMPORTER:
        raise RuntimeError("the Umbral price import is not installed (workers.umbral_import.install())")
    return IMPORTER[0](repo, doc, market_id, observed_at, now)


FALLBACK_AFTER_MS = 3 * 3_600_000       # Umbral silent this long: Blizzard snapshots are imported again


def delivery(repo: SQLiteRepository, now: int) -> dict:
    """Is Umbral Market actually feeding prices? {on, delivering, newest_at, age_ms, worker_off, why}.
    In Umbral mode the Blizzard sync and the data repo stand down only while Umbral delivers: when its newest
    snapshot is older than FALLBACK_AFTER_MS (or there is none, past the same grace after the mode was turned on),
    they run again as a fallback, so prices never go silently stale. worker_off: the download worker is switched
    off (GOLDINTEL_EXTERNAL_SALES=0 in settings.env), the usual reason it stops."""
    from ..config import worker_enabled
    on = is_on(repo)
    r = repo.one("SELECT MAX(observed_at) t FROM ingest_batch WHERE source=? AND status='ok'", (SOURCE,)) or {}
    newest = r.get("t") if isinstance(r, dict) else r["t"]
    since = repo.get_setting(SETTING + ".since", None)
    ref = newest if newest else (since if isinstance(since, int) else None)
    age = None if ref is None else max(0, now - int(ref))
    delivering = bool(on and age is not None and age <= FALLBACK_AFTER_MS)
    worker_off = not worker_enabled("GOLDINTEL_EXTERNAL_SALES")
    why = None
    if on and not delivering:
        why = ("Umbral Market has not delivered prices for "
               + (f"{age / 3_600_000:.1f} h" if age is not None else "a while")
               + (": its download is switched off (GOLDINTEL_EXTERNAL_SALES=0 in settings.env; remove that line and "
                  "restart)" if worker_off else ": see External sales downloads")
               + ". Blizzard snapshots are imported meanwhile so prices stay current.")
    return {"on": on, "delivering": delivering, "newest_at": newest, "age_ms": age, "worker_off": worker_off, "why": why}


def drop_old(repo: SQLiteRepository, market_id: str) -> int:
    """Raw rows of summary snapshots older than the newest KEEP_BATCHES of this market (their day is rolled up)."""
    old = [r["batch_id"] for r in repo.query(
        "SELECT batch_id FROM ingest_batch WHERE market_id=? AND source=? AND status='ok' ORDER BY observed_at DESC "
        "LIMIT -1 OFFSET ?", (market_id, SOURCE, KEEP_BATCHES))]
    n = 0
    for b in old:
        n += repo.conn.execute("DELETE FROM auction_observation WHERE batch_id=?", (b,)).rowcount
    if n:
        repo.commit()
    return n


def parse_history(doc: Any) -> tuple[list[tuple[str, int, int | None, int | None, int | None]], dict]:
    """Umbral's /history?house= document -> ([(item_key, epoch day, minp, mkt, qty)], report). Base items only (the
    file lists no variants). A day with no listings is absent (null in the file): unknown, never zero."""
    if (not isinstance(doc, dict) or not isinstance(doc.get("days"), list) or not isinstance(doc.get("fields"), list)
            or not isinstance(doc.get("items"), dict)):
        raise ParseError("umbral history: not an object with days, fields and items")
    f = doc["fields"]
    if "minp" not in f or "mkt" not in f:
        raise ParseError("umbral history: minp / mkt columns missing")
    i_min, i_mkt, i_qty = f.index("minp"), f.index("mkt"), (f.index("qty") if "qty" in f else None)
    days = []
    for d in doc["days"]:
        if isinstance(d, bool) or not isinstance(d, (int, float)) or not 1_500_000_000 <= d <= 4_000_000_000:
            raise ParseError(f"umbral history: day {d!r} is not unix seconds")
        days.append(int(d) // 86_400)
    rep = {"items": 0, "points": 0, "bad": 0}
    out: list[tuple[str, int, int | None, int | None, int | None]] = []
    for key, series in doc["items"].items():
        if not (isinstance(key, str) and key.isdigit() and int(key) > 0) or not isinstance(series, list) \
                or len(series) != len(days):
            rep["bad"] += 1
            continue
        rep["items"] += 1
        for day, p in zip(days, series):
            if not isinstance(p, list) or len(p) != len(f):
                continue
            minp, mkt = _pos_int(p[i_min]), _pos_int(p[i_mkt])
            if minp is None and mkt is None:
                continue
            out.append((key, day, minp, mkt, _pos_int(p[i_qty], 10 ** 9) if i_qty is not None else None))
    rep["points"] = len(out)
    return out, rep


def store_history(repo: SQLiteRepository, market_id: str, points: list[tuple], now: int) -> int:
    """Daily values into external_daily (source 'umbral': low = lowest buyout of the day, last = market value). They
    fill only days with no daily row of your own (market/history.summary), like the other third-party history."""
    repo.conn.executemany(
        """INSERT INTO external_daily (source, market_id, item_key, day, low, last, quantity, fetched_at)
           VALUES (?,?,?,?,?,?,?,?)
           ON CONFLICT(source, market_id, item_key, day) DO UPDATE SET low=excluded.low, last=excluded.last,
             quantity=excluded.quantity, fetched_at=excluded.fetched_at""",
        [(SOURCE, market_id, k, d, lo, mv, q, now) for k, d, lo, mv, q in points])
    repo.commit()
    return len(points)


# ── reading the stored history ────────────────────────────────────────────────────────
def daily_history(repo: SQLiteRepository, market_id: str, keys: list[str], day0: int) -> dict[str, list[list]]:
    """Umbral Market's daily history as stored (external_daily, source 'umbral') for these items from epoch day
    `day0`: {item_key: [[day, lowest buyout, market value, units listed], …]} oldest first. A day Umbral has nothing
    for is absent: a gap, never a zero. Read only; no request."""
    out: dict[str, list[list]] = {}
    for i in range(0, len(keys), 400):
        part = keys[i:i + 400]
        for r in repo.query(
                f"SELECT item_key, day, low, last, quantity FROM external_daily WHERE source=? AND market_id=? "
                f"AND item_key IN ({','.join('?' * len(part))}) AND day>=? ORDER BY item_key, day",
                (SOURCE, market_id, *part, day0)):
            out.setdefault(r["item_key"], []).append([r["day"], r["low"], r["last"], r["quantity"]])
    return out


def _change(pts: list[list], mkt: int | None, now: int, days: int) -> float | None:
    """Calculated: the latest market value against the stored daily market value `days` ago, in percent. The day
    itself or, when it is missing, the nearest stored day up to 2 days older; nothing older stands in for it (None)."""
    if not mkt or not pts:
        return None
    want = now // 86_400_000 - days
    old = next((p[2] for p in reversed(pts) if want - 2 <= p[0] <= want and p[2]), None)
    return None if not old else round(100.0 * (mkt - old) / old, 1)


def item_view(repo: SQLiteRepository, item_id: int, now: int, days: int = 400) -> dict:
    """One item across every house Umbral Market's list is held for (the houses you follow): the latest numbers per
    house, and each house's stored daily history. Read only; no request (the lists and histories arrive with the
    hourly whole-house downloads)."""
    key = str(int(item_id))
    houses = [dict(r) for r in repo.query(
        """SELECT u.market_id, m.region, m.ruleset, m.faction, m.realm, m.house_type, u.name, u.quality, u.minp, u.mkt, u.med, u.qty, u.n,
                  u.chg24, u.sold_per_day, u.sale_rate, u.avg_sale, u.scanned_at, u.fetched_at
           FROM umbral_item u LEFT JOIN market m ON m.market_id = u.market_id
           WHERE u.item_id=? AND u.bkey='' AND u.sfx='' ORDER BY u.market_id""", (int(item_id),))]
    day0 = now // 86_400_000 - max(1, min(400, int(days)))
    held = [r["market_id"] for r in repo.query(
        "SELECT DISTINCT market_id FROM external_daily WHERE source=? AND item_key=? AND day>=?", (SOURCE, key, day0))]
    history = []
    for mid in held:
        pts = daily_history(repo, mid, [key], day0).get(key, [])
        history.append({"market_id": mid, "points": pts,
                        "first_day": pts[0][0] if pts else None, "last_day": pts[-1][0] if pts else None})
    mine = {r["market_id"]: dict(r) for r in repo.query(
        "SELECT market_id, price, scanned_at FROM auctionator_price WHERE item_id=?", (int(item_id),))}
    for h in houses:
        a = mine.get(h["market_id"])
        h["my_scan"], h["my_scan_at"] = (a["price"], a["scanned_at"]) if a else (None, None)
        pts = next((x["points"] for x in history if x["market_id"] == h["market_id"]), [])
        h["chg7"], h["chg30"] = _change(pts, h["mkt"], now, 7), _change(pts, h["mkt"], now, 30)
        h["stale"] = bool(h["scanned_at"]) and now - h["scanned_at"] > STALE_AFTER_MS[SOURCE]
        if h["sold_per_day"] is not None:
            h["demand_external"] = "house"             # TSM's per-house figure via Umbral: the dashboard marks it
    return {"item_id": int(item_id), "item_key": key, "url": f"https://umbralmarket.com/forever/item/{int(item_id)}",
            "houses": houses, "history": history,
            "basis": ("Per house: lowest buyout, units and auctions are observed in Umbral Market's latest hourly scan; "
                      "market value (average of the cheapest 15% of units), median and 24 h change are calculated by "
                      "Umbral Market. History: one stored value a day per house (lowest buyout, market value, units), "
                      "as Umbral Market publishes it; a missing day is a gap. 7 and 30 day changes are calculated "
                      "here from those stored days.")}


# ── the whole-house list behind the Umbral Market page ─────────────────────────────────────────────────────
LIST_FIELDS = ("name", "q", "cls", "sub", "ilvl", "req", "minp", "mkt", "med", "qty", "n", "chg24",
               "sold_per_day", "sale_rate", "avg_sale")
SORTS = {"name": "name", "minp": "minp", "mkt": "mkt", "med": "med", "qty": "qty", "n": "n", "chg24": "chg24",
         "sold_per_day": "sold_per_day", "sale_rate": "sale_rate", "avg_sale": "avg_sale", "ilvl": "ilvl", "req": "req",
         "quality": "quality", "spread_pct": "spread_pct", "turnover": "turnover", "days_of_supply": "days_of_supply",
         "flip_net": "flip_net", "vendor_profit": "vendor_profit", "floor_value": "floor_value"}


def _text(v: Any, n: int = 120) -> str | None:
    return None if v is None or isinstance(v, (list, dict)) else str(v)[:n]


def _num(v: Any, lo: float, hi: float) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
        return None
    return float(v)


def store_list(repo: SQLiteRepository, doc: Any, market_id: str, scanned_at: int, now: int) -> dict:
    """Replace the market's umbral_item rows with this download (every row, variants included; by field NAME).
    A malformed document changes nothing."""
    if not isinstance(doc, dict) or not isinstance(doc.get("fields"), list) or not isinstance(doc.get("rows"), list):
        raise ParseError("umbral items: not an object with fields and rows lists")
    ix = {f: i for i, f in enumerate(doc["fields"]) if isinstance(f, str)}
    if "id" not in ix or "minp" not in ix:
        raise ParseError("umbral items: id / minp columns missing")
    rows: dict[tuple, tuple] = {}
    bad = 0
    for r in doc["rows"]:
        if not isinstance(r, list) or len(r) != len(doc["fields"]):
            bad += 1
            continue
        g = lambda f: r[ix[f]] if f in ix else None                    # noqa: E731
        iid = _pos_int(g("id"), 10 ** 7)
        if iid is None:
            bad += 1
            continue
        bkey, sfx = g("bkey"), g("sfx")
        bkey = "" if bkey in (None, "", iid, str(iid)) else str(bkey)[:80]
        sfx = "" if sfx in (None, "", 0, "0") else str(sfx)[:80]
        q, ilvl, req = _num(g("q"), 0, 10), _num(g("ilvl"), 0, 10 ** 4), _num(g("req"), 0, 10 ** 3)
        rate = _num(g("sale_rate"), 0, 1)
        rows[(iid, bkey, sfx)] = (
            market_id, iid, bkey, sfx, _text(g("name")), None if q is None else int(q), _text(g("cls"), 60),
            _text(g("sub"), 60), None if ilvl is None else int(ilvl), None if req is None else int(req),
            _pos_int(g("minp")), _pos_int(g("mkt")), _pos_int(g("med")), _pos_int(g("qty"), 10 ** 9),
            _pos_int(g("n"), 10 ** 9), _num(g("chg24"), -10 ** 6, 10 ** 6), _num(g("sold_per_day"), 0, 10 ** 7), rate,
            _pos_int(g("avg_sale")), scanned_at, now)
    if doc["rows"] and bad > 0.10 * len(doc["rows"]):
        raise ParseError(f"umbral items: {bad} of {len(doc['rows'])} rows malformed: refused")
    c = repo.conn
    c.execute("DELETE FROM umbral_item WHERE market_id=?", (market_id,))
    c.executemany("INSERT INTO umbral_item VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", list(rows.values()))
    repo.commit()
    return {"stored": len(rows), "bad": bad}


class BadFilter(ValueError):
    """A filter value that is not a number (the API answers 400: a filter is never silently dropped)."""


def _f(q: dict, key: str) -> float | None:
    v = q.get(key)
    if v in (None, ""):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise BadFilter(f"{key} must be a number, got {str(v)[:40]!r}") from None
    if not math.isfinite(x):
        raise BadFilter(f"{key} must be a finite number")
    return x


# The same page over Forever AH's rows when it is the price source (forever_ah.MODE): its lowest, 10th percentile,
# median, units and auctions in the list's columns; sales speed from TSM via Umbral where held (the owner's choice).
FAH_MODE = "foreverah"                  # forever_ah.MODE
FAH_LIST = """(SELECT f.market_id, f.item_id, '' AS bkey, '' AS sfx, f.name, f.quality, f.cls, f.sub, f.ilvl, f.req,
    f.min_unit AS minp, f.p10_unit AS mkt, f.median_unit AS med, f.quantity AS qty, f.listings AS n,
    f.median_chg AS chg24, t.sold_per_day, t.sale_rate, t.avg_sale, f.sold_per_day AS gone_per_day,
    f.market_value AS fah_value, f.snapshot_at AS scanned_at, f.fetched_at
  FROM foreverah_item f LEFT JOIN umbral_item t ON t.market_id = f.market_id AND t.item_id = f.item_id
    AND t.bkey = '' AND t.sfx = '')"""


def daily_history_fah(repo: SQLiteRepository, market_id: str, keys: list[str], day0: int) -> dict[str, list[list]]:
    """Forever AH mode: [[day, lowest, 10th percentile, units]] per item from the app's daily rollup of the hourly
    snapshots (price_daily), and before the switch from Forever AH's hourly history where it was fetched (daily
    lowest, average of the hours' 10th percentile, average units). A day with neither is absent: a gap."""
    out: dict[str, dict[int, list]] = {}
    for i in range(0, len(keys), 400):
        part = keys[i:i + 400]
        ints = [int(k) for k in part if k.isdigit()]
        if ints:
            for r in repo.query(
                    f"SELECT item_id, hour / 86400000 AS day, MIN(min_unit) lo, CAST(AVG(p10_unit) AS INTEGER) p10, "
                    f"CAST(AVG(quantity) AS INTEGER) q FROM foreverah_hourly WHERE market_id=? AND item_id IN "
                    f"({','.join('?' * len(ints))}) AND hour >= ? GROUP BY item_id, day", (market_id, *ints, day0 * 86_400_000)):
                out.setdefault(str(r["item_id"]), {})[r["day"]] = [r["day"], r["lo"], r["p10"], r["q"]]
        for r in repo.query(
                f"SELECT item_key, day, min_unit, p10_unit, units_listed FROM price_daily WHERE market_id=? AND item_key "
                f"IN ({','.join('?' * len(part))}) AND day >= ? AND instr(sources, 'foreverah') > 0", (market_id, *part, day0)):
            out.setdefault(r["item_key"], {})[r["day"]] = [r["day"], r["min_unit"], r["p10_unit"], r["units_listed"]]
    return {k: [v[d] for d in sorted(v)] for k, v in out.items()}


def list_items(repo: SQLiteRepository, market_id: str, q: dict, cut: float, now: int) -> dict:
    """The Umbral Market page: one house's latest list, filtered and sorted in SQL.
    Calculated per row (from Umbral's numbers; nothing estimated here beyond what Umbral / TSM estimate):
      spread_pct      how far the lowest price sits under the market value: (mkt - minp) / mkt
      flip_net        mkt after the auction house cut, less minp: buying ONE unit at the floor and reselling at the
                      market value (no deposit, no chance of sale: see the item's page for those)
      turnover        sold_per_day x avg_sale: TSM's estimated copper traded a day
      days_of_supply  qty / sold_per_day
      vendor_profit   the vendor's price less minp, when a vendor pays more than the floor (needs the item's vendor
                      price from your own game data)
      floor_value     minp x qty: what the whole listed supply would cost AT the floor (an upper bound on nothing: a
                      size indicator only)."""
    keep = 1.0 - cut
    fah_mode = repo.get_setting("market.source", "blizzard") == FAH_MODE   # forever_ah.mode_on (no import: cycles)
    src = FAH_LIST if fah_mode else "umbral_item"
    where: list[str] = ["u.market_id=?"]
    args: list[Any] = [market_id]
    text = str(q.get("q") or "").strip()[:80]
    if text:
        if text.isdigit():
            where.append("(u.item_id=? OR u.name LIKE ? ESCAPE '\\')")
            args += [int(text), "%" + text + "%"]
        else:
            where.append("u.name LIKE ? ESCAPE '\\'")
            args.append("%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    for key, col, op in (("quality_min", "u.quality", ">="), ("quality_max", "u.quality", "<="),
                         ("ilvl_min", "u.ilvl", ">="), ("ilvl_max", "u.ilvl", "<="),
                         ("req_min", "u.req", ">="), ("req_max", "u.req", "<="),
                         ("price_min", "u.minp", ">="), ("price_max", "u.minp", "<="),
                         ("qty_min", "u.qty", ">="), ("qty_max", "u.qty", "<="), ("n_min", "u.n", ">="),
                         ("chg_min", "u.chg24", ">="), ("chg_max", "u.chg24", "<="),
                         ("rate_min", "u.sale_rate", ">="), ("sold_min", "u.sold_per_day", ">="),
                         ("spread_min", "spread_pct", ">="), ("flip_min", "flip_net", ">="),
                         ("supply_days_max", "days_of_supply", "<="), ("turnover_min", "turnover", ">=")):
        v = _f(q, key)
        if v is not None:
            where.append(f"{col} {op} ?")              # a NULL (unknown) value never passes a filter on it
            args.append(v)
    quals = str(q.get("quality") or "").strip()
    if quals:                                          # the quality checkboxes: any of these (0 Poor .. 5 Legendary)
        try:
            picked = sorted({int(x) for x in quals.split(",") if x.strip() != ""})
        except ValueError:
            raise BadFilter("quality must be a comma-separated list of numbers 0 to 5") from None
        if not picked or picked[0] < 0 or picked[-1] > 7:
            raise BadFilter("quality must be a comma-separated list of numbers 0 to 5")
        where.append(f"u.quality IN ({','.join('?' * len(picked))})")
        args += picked
    if str(q.get("watch") or "0") == "1":              # Favorites: the items on your watchlist at this house
        where.append("CAST(u.item_id AS TEXT) IN (SELECT item_key FROM watchlist WHERE market_id=?)")
        args.append(market_id)
    for key, col in (("cls", "u.cls"), ("sub", "u.sub")):
        v = q.get(key)
        if v not in (None, ""):
            where.append(f"{col}=?")
            args.append(str(v)[:60])
    if str(q.get("variants") or "0") != "1":
        where.append("u.bkey='' AND u.sfx=''")
    if str(q.get("below_vendor") or "0") == "1":
        where.append("vendor_profit > 0")
    if str(q.get("has_sales") or "0") == "1":
        where.append("u.sold_per_day > 0")
    sort = SORTS.get(str(q.get("sort") or ""), "turnover")
    direction = "ASC" if str(q.get("dir") or "").lower() == "asc" else "DESC"
    try:
        limit = max(1, min(1000, int(q.get("limit") or 250)))
        offset = max(0, int(q.get("offset") or 0))
    except (TypeError, ValueError):
        limit, offset = 250, 0
    base = f"""SELECT u.*, i.vendor_sell,
                 CASE WHEN u.mkt > 0 AND u.minp IS NOT NULL THEN ROUND(100.0 * (u.mkt - u.minp) / u.mkt, 1) END AS spread_pct,
                 CASE WHEN u.mkt IS NOT NULL AND u.minp IS NOT NULL THEN CAST(u.mkt * {keep!r} AS INTEGER) - u.minp END AS flip_net,
                 CASE WHEN u.sold_per_day IS NOT NULL AND u.avg_sale IS NOT NULL THEN CAST(u.sold_per_day * u.avg_sale AS INTEGER) END AS turnover,
                 CASE WHEN u.sold_per_day > 0 AND u.qty IS NOT NULL THEN ROUND(u.qty / u.sold_per_day, 1) END AS days_of_supply,
                 CASE WHEN i.vendor_sell > 0 AND u.minp IS NOT NULL THEN i.vendor_sell - u.minp END AS vendor_profit,
                 CASE WHEN u.minp IS NOT NULL AND u.qty IS NOT NULL THEN u.minp * u.qty END AS floor_value
                 , f.min_unit AS fah_min, f.p10_unit AS fah_p10, f.median_unit AS fah_median, f.snapshot_at AS fah_snapshot
                 , a.price AS my_scan, a.scanned_at AS my_scan_at
               FROM {src} u LEFT JOIN item i ON i.item_id = u.item_id
               LEFT JOIN auctionator_price a ON a.market_id = u.market_id AND a.item_id = u.item_id
                 AND u.bkey = '' AND u.sfx = ''
               LEFT JOIN foreverah_item f ON f.market_id = u.market_id AND f.item_id = u.item_id
                 AND u.bkey = '' AND u.sfx = '' AND {0 if fah_mode else 1}"""
    sql = f"SELECT * FROM ({base}) u WHERE {' AND '.join(where)}"
    total = (repo.one(f"SELECT COUNT(*) n FROM ({sql})", tuple(args)) or {"n": 0})["n"]
    rows = [dict(r) for r in repo.query(
        f"{sql} ORDER BY ({sort} IS NULL), {sort} {direction}, u.item_id LIMIT ? OFFSET ?", (*args, limit, offset))]
    meta = repo.one(f"SELECT COUNT(*) n, MAX(scanned_at) scanned_at, MAX(fetched_at) fetched_at FROM {src} u "
                    "WHERE market_id=?", (market_id,)) or {"n": 0, "scanned_at": None, "fetched_at": None}
    classes = [dict(r) for r in repo.query(
        f"SELECT cls, sub, COUNT(*) n FROM {src} u WHERE market_id=? AND cls IS NOT NULL GROUP BY cls, sub "
        "ORDER BY cls, sub", (market_id,))]
    for r in rows:
        if r["sold_per_day"] is not None:
            r["demand_external"] = "house"             # TSM's per-house figure via Umbral: the dashboard marks it
        r["item_key"] = str(r["item_id"])
        r["variant"] = bool(r["bkey"] or r["sfx"])
        r["url"] = None if fah_mode else f"https://umbralmarket.com/forever/item/{r['item_id']}"
        if r["fah_snapshot"] is not None:          # Forever AH's numbers for the same item and house: a cross-check
            from .crosscheck import compare
            c = compare(r, {"min_unit": r["fah_min"], "p10_unit": r["fah_p10"], "snapshot_at": r["fah_snapshot"]})
            r["fah_low_gap_pct"], r["fah_agree"] = c["low_gap_pct"], c["agree"]
    if str(q.get("history") or "0") == "1" and rows:
        reader = daily_history_fah if fah_mode else daily_history
        hist = reader(repo, market_id, [r["item_key"] for r in rows if not r["variant"]], now // 86_400_000 - 30)
        for r in rows:
            pts = [] if r["variant"] else hist.get(r["item_key"], [])
            r["hist"] = pts                            # [[epoch day, lowest buyout, market value, units]], oldest first
            r["chg7"], r["chg30"] = _change(pts, r["mkt"], now, 7), _change(pts, r["mkt"], now, 30)
    age = None if not meta["scanned_at"] else now - meta["scanned_at"]
    if fah_mode:
        for r in rows:                                 # TSM's sales where held; Forever AH's own stays its own column
            r["demand_external"] = "house" if r["sold_per_day"] is not None else None
    return {"market_id": market_id, "rows": rows, "total": total, "house_items": meta["n"], "limit": limit,
            "offset": offset, "sort": sort, "dir": direction.lower(), "scanned_at": meta["scanned_at"],
            "fetched_at": meta["fetched_at"], "stale": age is not None and age > STALE_AFTER_MS[SOURCE],
            "cut": cut, "classes": classes, "source": FAH_MODE if fah_mode else SOURCE,
            "labels": ({"mkt": "10th percentile (Forever AH)", "med": "median (Forever AH)", "minp": "lowest (Forever AH)",
                        "chg24": "median change over 24 h (Forever AH)"} if fah_mode else {}),
            "foreverah": (repo.one("SELECT COUNT(*) n, MAX(snapshot_at) s FROM foreverah_item WHERE market_id=?",
                                   (market_id,)) or {"n": 0, "s": None}),
            "auctionator": (repo.one("SELECT COUNT(*) n, MAX(scanned_at) s FROM auctionator_price WHERE market_id=?",
                                     (market_id,)) or {"n": 0, "s": None}),
            "natures": {"observed": ["minp", "qty", "n"], "calculated": ["mkt", "med", "chg24", "spread_pct", "flip_net",
                                                                        "vendor_profit", "floor_value"],
                        "estimate": ["sold_per_day", "sale_rate", "avg_sale", "turnover", "days_of_supply"]}}
