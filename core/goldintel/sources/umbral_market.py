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
User-Agent naming the tool, "Data by Umbral Market" wherever these prices show, item names linked to Umbral's item
page, and nothing derived from this source is published: not to the data repo, the shared-sales service or the addon
data file (publishable() below; tests guard it).
"""
from __future__ import annotations

import json
import logging
import math
from typing import Any

from ..db.repository import SQLiteRepository
from ..ingest.parsers import ParseError
from ..models import ObservationIn, ParsedBatch, Rejection

log = logging.getLogger("goldintel.umbral_market")

SOURCE = "umbral"
SETTING = "market.source"                    # "blizzard" (default) | "umbral"
ADDON_FILE = "umbral.addon_file"             # default false: nothing built from Umbral's data enters the game file
KEEP_BATCHES = 3                             # newest summary snapshots kept per market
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
