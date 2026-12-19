"""Forever AH (https://forever-ah.com/api/), a second auction source beside Umbral Market. Opt-in (setting
foreverah.on, default off): nothing is requested until it is turned on.

What it gives Gold Intel (the owner's choice, 2026-12-13: a second price source, history and deals, and AI tools):
  * every house you follow, once an hour: the market list (/v1/houses/{key}/market) and the deals under market value and
    under vendor price (/v1/houses/{key}/deals?mode=market|vendor);
  * an item's daily history at a house, when you open its tab (/v1/houses/{key}/items/{id}/history), kept an hour;
  * a cross-check of Umbral Market's numbers per item and house (compare()).

Forever AH's page asks for: about one request a second, caching what you can (it refreshes about once an hour per
house), and a credit to "Forever AH" and Blizzard's Battle.net API as the source. So: requests are spaced GAP_S apart,
a house is fetched at most once an hour, CREDIT is shown wherever these numbers are, and nothing from this source is
uploaded or republished (NEVER_PUBLISH in external_sales).

Verified (2026-12-13, read from the live service): the /v1/houses fields (house_key, region, ruleset_id, house_id,
name, last_snapshot, house_type "real"|"unified"); house_id is Blizzard's auction house id (110-125), so a house maps to
a Gold Intel market through its Blizzard alias, never by name; the /market document (house, as_of,
change_window_hours, total, rows[{item, current{ts, min_unit, p10_unit, median_unit, mean_unit, quantity, listings},
prev_median_unit, prev_min_unit, median_change_pct, min_change_pct, stats{market_value, historical_value, trend_pct,
days_seen, sold_per_day}}]), 50 rows by default. Deals and history fields: from Forever AH's published shapes
(read 2026-12-13 for the WoW Intel client). NOT verified: the paging parameters of /market (limit, offset): fetch_market
stops and says so when a page repeats or comes back short, never loops, and never treats the missing rest as zero.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Callable

from ..db.repository import SQLiteRepository
from .http import HttpClient, RateLimited

SOURCE = "foreverah"
HOME = "https://forever-ah.com"
BASE = HOME + "/v1"
SETTING = "foreverah.on"                       # default off
STATE = "foreverah.state"                      # per-house fetch times, results and errors (no prices)
CREDIT = {"text": "Auction data from Forever AH · Blizzard Battle.net API", "url": HOME}
HOUSE_EVERY_MS = 3_600_000                     # Forever AH refreshes about hourly: a house at most once an hour
INDEX_EVERY_MS = 3_600_000
ITEM_EVERY_MS = 3_600_000                      # an item's history at a house: kept an hour
GAP_S = 1.0                                    # "keep to about one request a second"
PAGE = 500                                     # rows asked for per /market page (paging parameters: not verified)
MAX_PAGES = 40                                 # 20,000 rows: more than any house lists
HISTORY_DAYS = 90
QUALITY = {"POOR": 0, "COMMON": 1, "UNCOMMON": 2, "RARE": 3, "EPIC": 4, "LEGENDARY": 5, "ARTIFACT": 6, "HEIRLOOM": 7}
NATURES = {"observed": ["min_unit", "p10_unit", "median_unit", "quantity", "listings"],
           "calculated": ["median_chg", "min_chg"],
           "estimate": ["market_value", "historical_value", "trend_pct", "sold_per_day"]}


class ParseError(ValueError):
    pass


def is_on(repo: SQLiteRepository) -> bool:
    try:
        return repo.get_setting(SETTING, False) is True
    except Exception:  # noqa: BLE001 - no settings table: off
        return False


def _ms(iso: Any) -> int:
    """ISO 8601 UTC ("2026-11-28T22:23:00Z") -> epoch ms. Anything else is a ParseError (never 'now')."""
    if not isinstance(iso, str) or not iso:
        raise ParseError(f"not a timestamp: {iso!r}")
    try:
        d = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        raise ParseError(f"not a timestamp: {iso!r}") from None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return int(d.timestamp() * 1000)


def _int(v: Any, lo: int = 0, hi: int = 10**13) -> int | None:
    """A whole number in range, or None (missing). A bool, text, NaN or out-of-range value is None too: unknown,
    never 0."""
    if v is None or isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        return None
    return int(v) if lo <= v <= hi else None


def _num(v: Any, lo: float = -1e9, hi: float = 1e12) -> float | None:
    if v is None or isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        return None
    return float(v) if lo <= v <= hi else None


def _text(v: Any, n: int = 120) -> str | None:
    return v.strip()[:n] if isinstance(v, str) and v.strip() else None


# ── client ──────────────────────────────────────────────────────────────────────────────────────
class Client:
    """GETs against Forever AH, spaced GAP_S apart, with a User-Agent naming Gold Intel. One attempt per request:
    a 429 raises RateLimited and the caller stops for this cycle (the hourly cadence is the retry)."""

    def __init__(self, http: HttpClient | None = None, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.http = http or HttpClient(timeout=60, retries=0, max_wait_s=30)
        self.sleep, self.clock = sleep, clock
        self._last: float | None = None
        self.requests = 0

    def get(self, path: str, params: dict | None = None) -> Any:
        from .external_sales import user_agent
        if self._last is not None:
            wait = GAP_S - (self.clock() - self._last)
            if wait > 0:
                self.sleep(wait)
        self._last = self.clock()
        self.requests += 1
        return self.http.get_json(BASE + path, params, {"User-Agent": user_agent(), "Accept": "application/json"})


# ── houses ──────────────────────────────────────────────────────────────────────────────────────
def parse_houses(doc: Any) -> list[dict]:
    """/v1/houses -> [{house_key, region, house_id, house_type, name, snapshot_at}]. A list is required; a malformed
    entry is skipped (it is never guessed into a house)."""
    rows = doc.get("houses") if isinstance(doc, dict) else doc
    if not isinstance(rows, list):
        raise ParseError("forever ah houses: not a list")
    out = []
    for h in rows:
        if not isinstance(h, dict):
            continue
        key, hid = _int(h.get("house_key"), 1, 10**6), _int(h.get("house_id"), 0, 10**6)
        region = h.get("region")
        if key is None or hid is None or region not in ("us", "eu", "kr", "tw"):
            continue
        try:
            snap = _ms(h.get("last_snapshot"))
        except ParseError:
            snap = None
        out.append({"house_key": key, "region": region, "house_id": hid, "house_type": _text(h.get("house_type"), 20),
                    "name": _text(h.get("name")), "snapshot_at": snap})
    return out


def _state(repo: SQLiteRepository) -> dict:
    st = repo.get_setting(STATE, None)
    if not isinstance(st, dict):
        st = {}
    st.setdefault("houses", {})
    st.setdefault("items", {})
    return st


def _save_state(repo: SQLiteRepository, st: dict) -> None:
    if len(st["items"]) > 400:                 # item history fetch times: the newest 400 are kept
        st["items"] = dict(sorted(st["items"].items(), key=lambda kv: kv[1].get("at", 0))[-400:])
    repo.set_setting(STATE, st)
    repo.commit()


def house_index(repo: SQLiteRepository, client: Client, now: int, st: dict) -> list[dict]:
    """The /v1/houses list, read at most every INDEX_EVERY_MS (kept in the state)."""
    idx = st.get("index") or {}
    if idx.get("at") and now - idx["at"] < INDEX_EVERY_MS and isinstance(idx.get("houses"), list):
        return idx["houses"]
    houses = parse_houses(client.get("/houses"))
    st["index"] = {"at": now, "houses": houses}
    return houses


def house_key_for(houses: list[dict], region: str, house_id: int) -> int | None:
    """Forever AH's key of the REAL house with this Blizzard id in this region; None when there is none. The unified
    "All Auction Houses" pool (house_id 0) is never used for a market: it mixes factions."""
    for h in houses:
        if h["region"] == region and h["house_id"] == house_id and h["house_type"] == "real":
            return int(h["house_key"])
    return None


def market_of_key(repo: SQLiteRepository, houses: list[dict], key: int) -> str | None:
    """The Gold Intel market for a Forever AH house key, through the market's Blizzard alias."""
    from .external_read import market_house
    h = next((x for x in houses if x["house_key"] == key and x["house_type"] == "real"), None)
    if h is None:
        return None
    for r in repo.query("SELECT market_id FROM market_alias WHERE source='blizzard'"):
        if market_house(repo, r["market_id"]) == (h["region"], h["house_id"]):
            return str(r["market_id"])
    return None


# ── the market list ─────────────────────────────────────────────────────────────────────────────
def _item(it: Any) -> dict | None:
    if not isinstance(it, dict):
        return None
    iid = _int(it.get("item_id"), 1, 10**7)
    if iid is None:
        return None
    q = it.get("quality")
    return {"item_id": iid, "name": _text(it.get("name")), "quality": QUALITY.get(str(q).upper()) if q is not None else None,
            "cls": _text(it.get("item_class"), 60), "sub": _text(it.get("item_subclass"), 60),
            "ilvl": _int(it.get("item_level"), 0, 2000), "req": _int(it.get("required_level"), 0, 200),
            "vendor_sell": _int(it.get("sell_price"))}


def parse_market(doc: Any) -> tuple[int, int | None, list[dict], int]:
    """A /market page -> (snapshot ms, total or None, rows, rows skipped). Prices are copper per unit. A row without an
    item id or with no current listing figures is skipped and counted; a missing figure stays None."""
    if not isinstance(doc, dict) or not isinstance(doc.get("rows"), list):
        raise ParseError("forever ah market: not an object with rows")
    snap = _ms(doc.get("as_of") or (doc.get("house") or {}).get("last_snapshot"))
    total = _int(doc.get("total"), 0, 10**7)
    out, bad = [], 0
    for r in doc["rows"]:
        it = _item(r.get("item")) if isinstance(r, dict) else None
        cur = r.get("current") if isinstance(r, dict) else None
        if it is None or not isinstance(cur, dict):
            bad += 1
            continue
        stats = r.get("stats") if isinstance(r.get("stats"), dict) else {}
        it.update({"min_unit": _int(cur.get("min_unit"), 1), "p10_unit": _int(cur.get("p10_unit"), 1),
                   "median_unit": _int(cur.get("median_unit"), 1), "mean_unit": _int(cur.get("mean_unit"), 1),
                   "quantity": _int(cur.get("quantity")), "listings": _int(cur.get("listings")),
                   "prev_median_unit": _int(r.get("prev_median_unit"), 1),
                   "median_chg": _num(r.get("median_change_pct")), "min_chg": _num(r.get("min_change_pct")),
                   "market_value": _int(stats.get("market_value"), 1), "historical_value": _int(stats.get("historical_value"), 1),
                   "trend_pct": _num(stats.get("trend_pct")), "days_seen": _int(stats.get("days_seen"), 0, 100000),
                   "sold_per_day": _num(stats.get("sold_per_day"), 0)})
        out.append(it)
    return snap, total, out, bad


def fetch_market(client: Client, key: int) -> dict:
    """Every page of a house's market list. The paging parameters are not verified: a page whose items were already
    seen, or a short page before `total`, ends the read and is reported (complete=False, reason)."""
    rows: list[dict] = []
    seen: set[int] = set()
    snap, total, bad, reason = None, None, 0, None
    for page in range(MAX_PAGES):
        s, t, part, b = parse_market(client.get(f"/houses/{key}/market", {"limit": PAGE, "offset": page * PAGE}))
        snap = snap or s
        total = t if t is not None else total
        bad += b
        new = [r for r in part if r["item_id"] not in seen]
        if part and not new:
            reason = "paging not understood: a page repeated the rows already read"
            break
        rows += new
        seen.update(r["item_id"] for r in new)
        if total is not None and len(rows) >= total:
            break
        if len(part) < PAGE:
            if total is not None and len(rows) < total:
                reason = f"paging not understood: {len(rows)} of {total} rows came back"
            break
    else:
        reason = f"stopped after {MAX_PAGES} pages"
    complete = reason is None and (total is None or len(rows) >= total)
    return {"snapshot_at": snap, "total": total, "rows": rows, "bad": bad, "complete": complete, "reason": reason}


COLS = ("name", "quality", "cls", "sub", "ilvl", "req", "vendor_sell", "min_unit", "p10_unit", "median_unit", "mean_unit",
        "quantity", "listings", "prev_median_unit", "median_chg", "min_chg", "market_value", "historical_value",
        "trend_pct", "days_seen", "sold_per_day")


def store_market(repo: SQLiteRepository, market_id: str, got: dict, now: int) -> int:
    """The house's list replaced by this read. A partial read (complete False) replaces only the items it holds: the
    rest keep their older rows and their older snapshot time, so their age shows; nothing missing becomes zero."""
    if got["complete"]:
        repo.conn.execute("DELETE FROM foreverah_item WHERE market_id=?", (market_id,))
    repo.conn.executemany(
        f"INSERT OR REPLACE INTO foreverah_item (market_id, item_id, {', '.join(COLS)}, snapshot_at, fetched_at) "
        f"VALUES (?,?,{','.join('?' * len(COLS))},?,?)",
        [(market_id, r["item_id"], *[r[c] for c in COLS], got["snapshot_at"], now) for r in got["rows"]])
    repo.commit()
    return len(got["rows"])


# ── deals ───────────────────────────────────────────────────────────────────────────────────────
def parse_deals(doc: Any) -> tuple[int, list[dict], int]:
    if not isinstance(doc, dict) or not isinstance(doc.get("rows"), list):
        raise ParseError("forever ah deals: not an object with rows")
    snap = _ms(doc.get("as_of") or (doc.get("house") or {}).get("last_snapshot"))
    out, bad = [], 0
    for r in doc["rows"]:
        it = _item(r.get("item")) if isinstance(r, dict) else None
        unit = _int(r.get("unit_buyout"), 1) if isinstance(r, dict) else None
        if it is None or unit is None:
            bad += 1
            continue
        out.append({"item_id": it["item_id"], "name": it["name"], "quantity": _int(r.get("quantity"), 1, 10**6),
                    "unit_buyout": unit, "buyout": _int(r.get("buyout"), 1), "time_left": _text(r.get("time_left"), 20),
                    "market_value": _int(r.get("market_value"), 1), "vendor_sell": _int(r.get("sell_price")),
                    "sold_per_day": _num(r.get("sold_per_day"), 0), "discount_pct": _num(r.get("discount_pct")),
                    "profit": _int(r.get("profit"), -10**12), "days_to_sell": _num(r.get("days_to_sell"), 0)})
    return snap, out, bad


def store_deals(repo: SQLiteRepository, market_id: str, mode: str, snap: int, rows: list[dict], now: int) -> int:
    repo.conn.execute("DELETE FROM foreverah_deal WHERE market_id=? AND mode=?", (market_id, mode))
    repo.conn.executemany(
        """INSERT INTO foreverah_deal (market_id, mode, item_id, name, quantity, unit_buyout, buyout, time_left,
             market_value, vendor_sell, sold_per_day, discount_pct, profit, days_to_sell, seq, snapshot_at, fetched_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        [(market_id, mode, r["item_id"], r["name"], r["quantity"], r["unit_buyout"], r["buyout"], r["time_left"],
          r["market_value"], r["vendor_sell"], r["sold_per_day"], r["discount_pct"], r["profit"], r["days_to_sell"], i,
          snap, now) for i, r in enumerate(rows)])
    repo.commit()
    return len(rows)


# ── item history ────────────────────────────────────────────────────────────────────────────────
def parse_history(doc: Any) -> list[tuple[int, int | None, int | None, int | None]]:
    """/history?resolution=day -> [(epoch day, lowest unit, median unit, units)]. A point without a usable timestamp is
    skipped; a missing figure stays None."""
    if not isinstance(doc, dict) or not isinstance(doc.get("points"), list):
        raise ParseError("forever ah history: not an object with points")
    out: dict[int, tuple[int, int | None, int | None, int | None]] = {}
    for p in doc["points"]:
        if not isinstance(p, dict):
            continue
        try:
            day = _ms(p.get("ts")) // 86_400_000
        except ParseError:
            continue
        out[day] = (day, _int(p.get("min_unit"), 1), _int(p.get("median_unit"), 1), _int(p.get("quantity")))
    return [out[d] for d in sorted(out)]


def store_history(repo: SQLiteRepository, market_id: str, item_id: int, points: list, now: int) -> int:
    """Daily points into external_daily under source 'foreverah' (low = lowest unit buyout, last = median unit, quantity
    = units). The price-history fill readers take only 'ahfyi' and 'umbral', so these never stand in for your own
    days: they are shown as their own series."""
    repo.conn.executemany(
        """INSERT INTO external_daily (source, market_id, item_key, day, low, last, quantity, fetched_at)
           VALUES (?,?,?,?,?,?,?,?)
           ON CONFLICT(source, market_id, item_key, day) DO UPDATE SET low=excluded.low, last=excluded.last,
             quantity=excluded.quantity, fetched_at=excluded.fetched_at""",
        [(SOURCE, market_id, str(item_id), d, lo, med, q, now) for d, lo, med, q in points])
    repo.commit()
    return len(points)


def fetch_item_history(repo: SQLiteRepository, market_id: str, item_id: int, now: int,
                       client: Client | None = None) -> dict:
    """One item's daily history at one house, at most once an hour per item and house (one request). Returns what
    happened; the stored points are read with daily_history()."""
    from .external_read import market_house
    if not active(repo):
        return {"state": "off"}
    st = _state(repo)
    tag = f"{market_id}|{int(item_id)}"
    last = st["items"].get(tag) or {}
    if last.get("at") and now - last["at"] < ITEM_EVERY_MS:
        return {"state": "cached", "at": last["at"], "points": last.get("points")}
    h = market_house(repo, market_id)
    if h is None:
        return {"state": "no_house", "why": "this market has no Blizzard house id to match a Forever AH house"}
    client = client or Client()
    try:
        houses = house_index(repo, client, now, st)
        key = house_key_for(houses, *h)
        if key is None:
            _save_state(repo, st)
            return {"state": "no_house", "why": f"Forever AH lists no {h[0].upper()} house {h[1]}"}
        frm = datetime.fromtimestamp((now - HISTORY_DAYS * 86_400_000) / 1000, timezone.utc).strftime("%Y-%m-%dT00:00:00Z")
        pts = parse_history(client.get(f"/houses/{key}/items/{int(item_id)}/history", {"from": frm, "resolution": "day"}))
        n = store_history(repo, market_id, int(item_id), pts, now)
        if mode_on(repo):                              # the price source: the 62 hourly days too (one more request)
            fetch_hourly(repo, client, key, market_id, int(item_id), now)
            st.setdefault("hourly", {})[f"{market_id}|{int(item_id)}"] = now
        st["items"][tag] = {"at": now, "points": n}
        _save_state(repo, st)
        return {"state": "ok", "at": now, "points": n}
    except RateLimited as e:
        st["items"][tag] = {"at": now, "error": "rate limited"}
        _save_state(repo, st)
        return {"state": "error", "error": f"Forever AH asked to slow down (retry after {int(e.retry_after_s)} s)"}
    except Exception as e:  # noqa: BLE001
        st["items"][tag] = {"at": now, "error": str(e)[:200]}
        _save_state(repo, st)
        return {"state": "error", "error": str(e)[:200]}


# ── the hourly cycle ────────────────────────────────────────────────────────────────────────────
def sync(repo: SQLiteRepository, http: HttpClient | None = None, now: int | None = None, force: bool = False,
         client: Client | None = None) -> dict:
    """Each house you follow (external_sales.wanted_houses) that Forever AH lists, at most once an hour: the market
    list, then deals under market value and under vendor price. A failure is recorded per house and the others go on;
    a 429 ends the cycle."""
    from .external_sales import wanted_houses
    now = now or int(time.time() * 1000)
    if not active(repo):
        return {"state": "off"}
    client = client or Client(http)
    st = _state(repo)
    out: dict[str, Any] = {"state": "ok", "houses": [], "skipped": [], "failed": []}
    try:
        houses = house_index(repo, client, now, st)
    except Exception as e:  # noqa: BLE001
        st["index_error"] = {"at": now, "error": str(e)[:200]}
        _save_state(repo, st)
        return {"state": "error", "error": str(e)[:200]}
    for region, hid, market_id in wanted_houses(repo, now):
        key = house_key_for(houses, region, hid)
        hs = st["houses"].setdefault(market_id, {})
        if key is None:
            hs.update({"key": None, "why": f"Forever AH lists no {region.upper()} house {hid}"})
            out["skipped"].append(market_id)
            continue
        if not force and hs.get("at") and now - hs["at"] < HOUSE_EVERY_MS:
            continue
        hs.update({"key": key, "at": now})
        try:
            got = fetch_market(client, key)
            n = store_market(repo, market_id, got, now)
            if mode_on(repo):
                # the price source: this list is the house's snapshot (a partial read is a partial snapshot)
                imp = import_snapshot(repo, market_id, got, now)
                hs["import"] = {k: imp.get(k) for k in ("batch_id", "accepted", "rejected", "duplicate")}
            deals = {}
            for mode in ("market", "vendor"):
                snap, rows, _bad = parse_deals(client.get(f"/houses/{key}/deals", {"mode": mode}))
                deals[mode] = store_deals(repo, market_id, mode, snap, rows, now)
            hs.update({"ok_at": now, "items": n, "total": got["total"], "complete": got["complete"], "reason": got["reason"],
                       "bad": got["bad"], "snapshot_at": got["snapshot_at"], "deals": deals, "error": None})
            out["houses"].append({"market_id": market_id, "items": n, "complete": got["complete"]})
        except RateLimited as e:
            hs["error"] = f"rate limited (retry after {int(e.retry_after_s)} s)"
            out["failed"].append(market_id)
            out["state"] = "rate_limited"
            break
        except Exception as e:  # noqa: BLE001
            hs["error"] = str(e)[:200]
            out["failed"].append(market_id)
    if mode_on(repo) and out["state"] == "ok":
        # 62-day hourly histories of the items that matter, in what is left of the cycle
        try:
            out["hourly"] = backfill(repo, client, houses, now, st=st)
        except Exception as e:  # noqa: BLE001
            out["hourly"] = {"error": str(e)[:200]}
    out["requests"] = client.requests
    _save_state(repo, st)
    return out


# ── reading ─────────────────────────────────────────────────────────────────────────────────────
def status(repo: SQLiteRepository, now: int) -> dict:
    """What the dashboard shows about the source: on/off, per house when it was read and what came back."""
    st = _state(repo)
    hs = {m: {k: v for k, v in h.items() if k != "key"} | {"key": h.get("key")} for m, h in st["houses"].items()}
    return {"on": active(repo), "mode": mode_on(repo), "credit": dict(CREDIT), "houses": hs, "index_error": st.get("index_error"),
            "every_ms": HOUSE_EVERY_MS, "now": now}


def item_rows(repo: SQLiteRepository, item_id: int, now: int) -> list[dict]:
    """The item's latest Forever AH row at each house held, with its age."""
    rows = [dict(r) for r in repo.query("SELECT * FROM foreverah_item WHERE item_id=? ORDER BY market_id", (int(item_id),))]
    for r in rows:
        r["stale"] = now - r["snapshot_at"] > 3 * 3_600_000
    return rows


from .crosscheck import AGREE_PCT, compare  # noqa: E402,F401 - kept here for callers of forever_ah.compare


def movers(repo: SQLiteRepository, market_id: str, now: int, limit: int = 25, min_qty: int = 5) -> dict:
    """Risers and fallers of the median over Forever AH's change window, from the stored list (no request). Thin items
    (fewer than min_qty units) are left out: one listing moves the median by itself."""
    q = """SELECT item_id, name, quality, median_unit, prev_median_unit, median_chg, quantity, listings, sold_per_day,
                  snapshot_at FROM foreverah_item WHERE market_id=? AND median_chg IS NOT NULL AND quantity >= ?
           ORDER BY median_chg {d}, item_id LIMIT ?"""
    up = [dict(r) for r in repo.query(q.format(d="DESC"), (market_id, min_qty, limit))]
    down = [dict(r) for r in repo.query(q.format(d="ASC"), (market_id, min_qty, limit))]
    meta = repo.one("SELECT MAX(snapshot_at) s FROM foreverah_item WHERE market_id=?", (market_id,)) or {}
    snap: int | None = meta.get("s")
    return {"market_id": market_id, "risers": [r for r in up if r["median_chg"] > 0],
            "fallers": [r for r in down if r["median_chg"] < 0], "snapshot_at": snap,
            "stale": snap is not None and now - snap > 3 * 3_600_000, "min_qty": min_qty, "credit": dict(CREDIT),
            "basis": "median unit price now against Forever AH's change window (24 h); calculated by Forever AH"}


def deals(repo: SQLiteRepository, market_id: str, mode: str, now: int, cut: float, limit: int = 100) -> dict:
    """Forever AH's latest deals at this house, with Gold Intel's own net per unit beside Forever AH's figure:
    market mode = its market value after this house's cut, less the unit buyout (no deposit: buying needs none, and
    reposting is a separate decision); vendor mode = the vendor price less the unit buyout (no cut at a vendor)."""
    if mode not in ("market", "vendor"):
        raise ValueError("mode must be market or vendor")
    rows = [dict(r) for r in repo.query(
        "SELECT * FROM foreverah_deal WHERE market_id=? AND mode=? ORDER BY seq LIMIT ?", (market_id, mode, int(limit)))]
    for r in rows:
        if mode == "market":
            r["net_unit"] = None if not r["market_value"] else int(r["market_value"] * (1 - cut)) - r["unit_buyout"]
        else:
            r["net_unit"] = None if not r["vendor_sell"] else r["vendor_sell"] - r["unit_buyout"]
        r["net_total"] = None if r["net_unit"] is None or not r["quantity"] else r["net_unit"] * r["quantity"]
    snap: int | None = rows[0]["snapshot_at"] if rows else None
    return {"market_id": market_id, "mode": mode, "rows": rows, "snapshot_at": snap, "cut": cut,
            "stale": snap is not None and now - snap > 3 * 3_600_000, "credit": dict(CREDIT),
            "basis": ("single auctions Forever AH found under its market value (market) or under the vendor price "
                      "(vendor). net_unit is Gold Intel's: market value after the house cut less the buyout, or vendor "
                      "price less the buyout. Market value is Forever AH's estimate; a sale is not guaranteed.")}


def install() -> None:
    """Hook the hourly sync into the external-sources worker (workers/start.py), and the price import."""
    from . import external_sales
    external_sales.EXTRA_SYNC = lambda repo, http, now, force: sync(repo, http, now, force)
    # the price import (workers/foreverah_import.install) is registered by workers/start.py: no import from here


def item_view(repo: SQLiteRepository, item_id: int, market_id: str, now: int) -> dict:
    """The item page's Forever AH tab: the item's row at each house held (with a cross-check against Umbral Market's
    row at the same house), and its stored daily history at `market_id`. No request."""
    rows = item_rows(repo, item_id, now)
    umb = {r["market_id"]: dict(r) for r in repo.query(
        "SELECT market_id, minp, mkt, scanned_at FROM umbral_item WHERE item_id=? AND bkey='' AND sfx=''", (int(item_id),))}
    for r in rows:
        r["vs_umbral"] = compare(umb.get(r["market_id"]), r) if r["market_id"] in umb else None
    hist = [[x["day"], x["low"], x["last"], x["quantity"]] for x in repo.query(
        "SELECT day, low, last, quantity FROM external_daily WHERE source=? AND market_id=? AND item_key=? ORDER BY day",
        (SOURCE, market_id, str(int(item_id))))]
    return {"item_id": int(item_id), "market_id": market_id, "on": is_on(repo), "houses": rows, "history": hist,
            "history_fetch": _state(repo)["items"].get(f"{market_id}|{int(item_id)}") or None, "credit": dict(CREDIT),
            "natures": NATURES,
            "basis": "history: one point a day (lowest unit buyout, median unit price, units) as Forever AH publishes "
                     "it; a missing day is a gap."}


# ═════════════════════════════════════════════════════════════════════════════════════════════════
# Forever AH as THE price source (market.source = "foreverah"; the owner's decision, 2026-12-13)
# ═════════════════════════════════════════════════════════════════════════════════════════════════
# Each house's hourly market list becomes Gold Intel's price snapshot (ingest source 'foreverah', a modelled
# three-level book from lowest / 10th percentile / median / units / auctions: umbral_market.summary_book), so every
# page and the game file run on it. The Blizzard sync, the shared data repo and Umbral's price import stand down, with
# NO fallback (the owner's choice): when Forever AH stops delivering, prices show their age and Data health says
# why. Sales speed keeps TradeSkillMaster's recorded sales relayed by Umbral Market (the owner's choice), credited.
# History: the hourly snapshots roll up into the app's daily history; the past 62 days of HOURLY history come from
# Forever AH per item (it has no whole-house history), for the items that matter (backfill_candidates) and for any
# item you open, within the same one-request-a-second pace.
MODE = "foreverah"                              # value of market.source
MODE_SETTING = "market.source"
MODE_SINCE = "market.source.since"
STALE_AFTER_MS = 3 * 3_600_000
DEPTH_NOTE = ("Depth modelled from Forever AH's lowest, 10th-percentile and median unit prices and its unit and "
              "auction counts: the first unit at the lowest price, the cheapest 15% around the 10th percentile, the "
              "rest at the median. Individual auctions are on the item's Auctions view.")
KEEP_BATCHES = 4                                # raw snapshot rows kept per house (each day is rolled up first): 4,
#                                                 so confidence's sample factor can reach 1.0 (market/history.confidence)
HOURLY_DAYS = 62
BACKFILL_EVERY_MS = 24 * 3_600_000              # an item's hourly history is refreshed at most once a day
BACKFILL_PER_CYCLE = 600                        # requests a cycle (10 min at one a second), after the market lists


def mode_on(repo: SQLiteRepository) -> bool:
    try:
        return repo.get_setting(MODE_SETTING, "blizzard") == MODE
    except Exception:  # noqa: BLE001 - no settings table yet
        return False


def active(repo: SQLiteRepository) -> bool:
    """Requests are made: the second-source switch, or the price-source mode (which needs it)."""
    return is_on(repo) or mode_on(repo)


from .foreverah_summary import parse_summary, summary_doc  # noqa: E402,F401 - the snapshot format lives there


# the import needs the ingest and rollup services: workers/foreverah_import.py registers it here (import cycles)
IMPORTER: list = []


def import_snapshot(repo: SQLiteRepository, market_id: str, got: dict, now: int) -> dict:
    if not IMPORTER:
        raise RuntimeError("the Forever AH price import is not installed (workers.foreverah_import.install())")
    return IMPORTER[0](repo, market_id, got, now)


def drop_old(repo: SQLiteRepository, market_id: str) -> int:
    """Raw rows of snapshots older than the newest KEEP_BATCHES of this market (their day is rolled up first)."""
    old = [r["batch_id"] for r in repo.query(
        "SELECT batch_id FROM ingest_batch WHERE market_id=? AND source=? AND status IN ('ok','partial') "
        "ORDER BY observed_at DESC LIMIT -1 OFFSET ?", (market_id, SOURCE, KEEP_BATCHES))]
    n = 0
    for b in old:
        n += repo.conn.execute("DELETE FROM auction_observation WHERE batch_id=?", (b,)).rowcount
    if n:
        repo.commit()
    return n


def delivery(repo: SQLiteRepository, now: int) -> dict:
    """In the Forever AH mode: is it delivering? {on, delivering, newest_at, age_ms, why}. No fallback: a stale
    source is reported (Data health, the header), never replaced."""
    from ..config import worker_enabled
    on = mode_on(repo)
    r = repo.one("SELECT MAX(observed_at) t FROM ingest_batch WHERE source=? AND status IN ('ok','partial')",
                 (SOURCE,)) or {}
    newest = r["t"] if r else None
    since = repo.get_setting(MODE_SINCE, None)
    ref = newest if newest else (since if isinstance(since, int) else None)
    age = None if ref is None else max(0, now - int(ref))
    delivering = bool(on and age is not None and age <= STALE_AFTER_MS)
    worker_off = not worker_enabled("GOLDINTEL_EXTERNAL_SALES")
    why = None
    if on and not delivering:
        why = ("Forever AH has not delivered prices for " + (f"{age / 3_600_000:.1f} h" if age is not None else "a while")
               + (": its download is switched off (GOLDINTEL_EXTERNAL_SALES=0 in settings.env; remove that line and "
                  "restart)" if worker_off else ": see Settings → Sync & sharing → Forever AH")
               + ". Prices are shown with their age; no other source stands in (your choice).")
    return {"on": on, "delivering": delivering, "newest_at": newest, "age_ms": age, "worker_off": worker_off, "why": why}


# ── hourly history (62 days) ────────────────────────────────────────────────────────────────────
def parse_hourly(doc: Any) -> list[tuple[int, int | None, int | None, int | None, int | None]]:
    """/history?resolution=hour -> [(hour ms, lowest, p10, median, units)], one per hour, oldest first."""
    if not isinstance(doc, dict) or not isinstance(doc.get("points"), list):
        raise ParseError("forever ah history: not an object with points")
    out: dict[int, tuple] = {}
    for p in doc["points"]:
        if not isinstance(p, dict):
            continue
        try:
            hour = _ms(p.get("ts")) // 3_600_000 * 3_600_000
        except ParseError:
            continue
        out[hour] = (hour, _int(p.get("min_unit"), 1), _int(p.get("p10_unit"), 1), _int(p.get("median_unit"), 1),
                     _int(p.get("quantity")))
    return [out[h] for h in sorted(out)]


def store_hourly(repo: SQLiteRepository, market_id: str, item_id: int, points: list, now: int) -> int:
    repo.conn.executemany(
        """INSERT INTO foreverah_hourly (market_id, item_id, hour, min_unit, p10_unit, median_unit, quantity)
           VALUES (?,?,?,?,?,?,?) ON CONFLICT(market_id, item_id, hour) DO UPDATE SET min_unit=excluded.min_unit,
             p10_unit=excluded.p10_unit, median_unit=excluded.median_unit, quantity=excluded.quantity""",
        [(market_id, int(item_id), h, lo, p10, med, q) for h, lo, p10, med, q in points])
    repo.conn.execute("DELETE FROM foreverah_hourly WHERE market_id=? AND item_id=? AND hour < ?",
                      (market_id, int(item_id), now - HOURLY_DAYS * 86_400_000))
    repo.commit()
    return len(points)


def fetch_hourly(repo: SQLiteRepository, client: Client, key: int, market_id: str, item_id: int, now: int) -> int:
    frm = datetime.fromtimestamp((now - HOURLY_DAYS * 86_400_000) / 1000, timezone.utc).strftime("%Y-%m-%dT%H:00:00Z")
    pts = parse_hourly(client.get(f"/houses/{key}/items/{int(item_id)}/history", {"from": frm, "resolution": "hour"}))
    n = store_hourly(repo, market_id, item_id, pts, now)
    # the days too, so daily charts and the 7 / 30 day changes have the full 62 days
    days: dict[int, list] = {}
    for h, lo, _p10, med, q in pts:
        days.setdefault(h // 86_400_000, []).append((lo, med, q))
    store_history(repo, market_id, int(item_id), [
        (d, min((x[0] for x in v if x[0]), default=None),
         sorted(x[1] for x in v if x[1])[len([x for x in v if x[1]]) // 2] if any(x[1] for x in v) else None,
         v[-1][2]) for d, v in sorted(days.items())], now)
    return n


def hourly(repo: SQLiteRepository, market_id: str, item_id: int, now: int, days: int = HOURLY_DAYS) -> list[list]:
    return [[r["hour"], r["min_unit"], r["p10_unit"], r["median_unit"], r["quantity"]] for r in repo.query(
        "SELECT hour, min_unit, p10_unit, median_unit, quantity FROM foreverah_hourly WHERE market_id=? AND item_id=? "
        "AND hour >= ? ORDER BY hour", (market_id, int(item_id), now - days * 86_400_000))]


def backfill_candidates(repo: SQLiteRepository, markets: list[str], limit: int = 2000) -> list[tuple[str, int, str]]:
    """(market, item, why) whose 62-day hourly history is worth keeping, most useful first (the owner's choice):
    your watchlist and cart, the reagents and outputs of recipes your characters know, then the current top
    opportunities (the Trading Desk's stored build, and Forever AH's deals)."""
    import json as _json
    out: list[tuple[str, int, str]] = []
    seen: set[tuple[str, int]] = set()

    def add(m: str, k: Any, why: str) -> None:
        try:
            iid = int(str(k).split("|")[0])
        except (TypeError, ValueError):
            return
        if iid > 0 and m in markets and (m, iid) not in seen and len(out) < limit:
            seen.add((m, iid))
            out.append((m, iid, why))
    for r in repo.query("SELECT market_id, item_key FROM watchlist ORDER BY created_at DESC"):
        add(r["market_id"], r["item_key"], "watchlist")
    cart = repo.get_setting("cart") or []
    for c in cart if isinstance(cart, list) else []:
        if isinstance(c, dict):
            for m in markets:                                   # a cart line names houses by faction: every followed one
                add(m, c.get("id"), "cart")
    known = [r["item_id"] for r in repo.query(
        """SELECT DISTINCT x.item_id FROM character_recipe cr
             JOIN (SELECT recipe_id, item_id FROM recipe_reagent UNION SELECT recipe_id, item_id FROM recipe_output) x
             ON x.recipe_id = cr.recipe_id LIMIT 1500""")]
    for m in markets:
        for iid in known:
            add(m, iid, "crafting")
    for r in repo.query("SELECT market_id, body FROM opportunity_snapshot"):
        try:
            body = _json.loads(r["body"])
        except (ValueError, TypeError):
            continue
        keys: list = []

        def walk(x: Any) -> None:
            if len(keys) >= 60:
                return
            if isinstance(x, dict):
                if "item_key" in x:
                    keys.append(x["item_key"])
                for v in x.values():
                    walk(v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)
        walk(body)
        for k in keys:
            add(r["market_id"], k, "top opportunity")
    for r in repo.query("SELECT market_id, item_id FROM foreverah_deal ORDER BY seq LIMIT 200"):
        add(r["market_id"], r["item_id"], "top opportunity")
    return out


def backfill(repo: SQLiteRepository, client: Client, houses: list[dict], now: int, budget: int = BACKFILL_PER_CYCLE,
             st: dict | None = None) -> dict:
    """Spend up to `budget` requests on 62-day hourly histories of backfill_candidates not refreshed in a day.
    A 429 stops the cycle; each item's last fetch is remembered (no item twice a day)."""
    from .external_read import market_house
    st = st if st is not None else _state(repo)
    done = st.setdefault("hourly", {})
    markets = [m for m in st["houses"] if st["houses"][m].get("key")]
    got: dict[str, Any] = {"fetched": 0, "skipped_recent": 0, "failed": 0, "queue": 0}
    queue = [c for c in backfill_candidates(repo, markets)
             if now - (done.get(f"{c[0]}|{c[1]}") or 0) >= BACKFILL_EVERY_MS]
    got["queue"] = len(queue)
    for m, iid, _why in queue[:budget]:
        key = st["houses"][m].get("key")
        h = market_house(repo, m)
        if not key or h is None:
            continue
        try:
            fetch_hourly(repo, client, key, m, iid, now)
            done[f"{m}|{iid}"] = now
            got["fetched"] += 1
        except RateLimited:
            got["stopped"] = "rate limited"
            break
        except Exception:  # noqa: BLE001 - one item's failure never stops the queue
            got["failed"] += 1
            done[f"{m}|{iid}"] = now                     # don't retry it until tomorrow
    if len(done) > 20000:
        st["hourly"] = dict(sorted(done.items(), key=lambda kv: kv[1])[-20000:])
    return got
