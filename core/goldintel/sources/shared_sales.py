"""Shared sales (opt-in): pooled auction sales from every Gold Intel user who turns sharing on.

Blizzard's API shows what is listed, never what sold; each player only learns their own sales, from auction
mail. With "Share my sales" on, the app sends the collector (collector/ in this repo: a Cloudflare Worker)
one row per house, item and UTC day of the last DAYS days: units sold and gross copper (auction_mail rows of
kind 'sale'). Nothing else: no character, no buyer, no gold, no time of day. The collector publishes a house,
item and day only when MIN_CONTRIBUTORS (2, collector/wrangler.toml) different installs sold it; with only two
sharers, each can work out the other's sales for that item and day. "Use shared sales" (on) downloads those totals hourly for your houses into community_sales.

What a published row means: `units` is what the contributors sold together, a floor of the market's sales
(not its total); `median_unit` is the median of the contributors' own average prices (one vote each).

Gap scans (opt-in, "Share my gap scans", off by default): Blizzard updates each house about hourly; between
updates, an addon scan is fresher than anything the API has. With sharing on, every complete addon scan taken
GAP_MIN_MS (20 minutes) or more after your newest Blizzard snapshot of that house is sent as one row per item:
lowest unit price, units listed, listings (all public on the auction house), plus the scan's time and that
Blizzard snapshot's time. The collector keeps only scans inside a gap and publishes them until the house's next
Blizzard update; "Use shared sales" downloads them every SCAN_EVERY_S into community_scan. They are shown beside
your data ("players saw ... N min ago, newer than Blizzard's snapshot") and never replace it.

The collector's address: DEFAULT_URL (the project's collector), setting shared_sales.url (an empty value turns it
off), or GOLDINTEL_SHARED_SALES_URL (settings.env). With "Share my sales" off (the default) only downloads happen. The install's token (from the collector's /v1/register) lives
in shared-sales.token beside the database (0600), never in the database.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from pathlib import Path

from .. import atomicfile
from ..db.repository import SQLiteRepository, now_ms
from .http import HttpClient, HttpError

log = logging.getLogger("goldintel.shared_sales")

DAY_MS = 86_400_000
DAYS = 14                                   # uploaded and downloaded window
FORMAT = 1
SHARE = "shared_sales.share"                # default off: nothing is sent until you turn it on
USE = "shared_sales.use"                    # default on: download the pooled totals
SHARE_SCANS = "shared_sales.share_scans"    # default off: gap scans are sent only when you turn this on
SCAN_STATE = "shared_sales.scan_state"
SCAN_SENT = "shared_sales.scan_sent"        # {market: observed_at of the newest scan sent}
GAP_MIN_MS = 20 * 60_000                    # a scan this long after Blizzard's newest snapshot is in a gap
SCAN_MAX_AGE_MS = 2 * 3_600_000             # older scans are never sent (the collector refuses them too)
SCAN_SHOW_MS = 3 * 3_600_000                # pooled points older than this are not shown
SCAN_EVERY_S = 600                          # gap scans: every 10 minutes; sales stay hourly
SALES_EVERY_MS = 3_600_000
SCAN_BATCHES_PER_CYCLE = 3                  # per house
SCAN_MAX_ROWS = 5000
URL = "shared_sales.url"
DEFAULT_URL = "https://goldintel-shared.jjansendev.workers.dev"   # the project's collector (collector/README.md)
STATE = "shared_sales.state"
TOKEN_FILE = "shared-sales.token"
MARKET_RE = re.compile(r"^forever\.(us|eu|kr|tw)\.(pvp|pve|hc|hardcore|sod|era)\.(alliance|horde|neutral)$")
_URL_RE = re.compile(r"^https://[A-Za-z0-9.-]+(:[0-9]+)?(/[A-Za-z0-9._/-]*)?$")
_lock = threading.Lock()


def collector_url(repo: SQLiteRepository) -> str:
    v = os.environ.get("GOLDINTEL_SHARED_SALES_URL")
    if v is None:
        v = repo.get_setting(URL, None)
        v = DEFAULT_URL if v is None else (v or "")        # "" saved = turned off; never saved = the default
    v = str(v).strip().rstrip("/")
    return v if _URL_RE.match(v) else ""


def valid_url(v: str) -> bool:
    return v == "" or bool(_URL_RE.match(v.strip().rstrip("/")))


def sharing(repo: SQLiteRepository) -> bool:
    return bool(repo.get_setting(SHARE, False))


def sharing_scans(repo: SQLiteRepository) -> bool:
    return bool(repo.get_setting(SHARE_SCANS, False))


def using(repo: SQLiteRepository) -> bool:
    return bool(repo.get_setting(USE, True))


def token_path(repo: SQLiteRepository) -> Path | None:
    p = getattr(repo, "path", None)
    if not p or p == ":memory:" or str(p).startswith("file:"):
        return None
    return Path(p).expanduser().resolve().parent / TOKEN_FILE


def _read_token(repo: SQLiteRepository) -> str | None:
    p = token_path(repo)
    if p is None:
        return getattr(repo, "_shared_sales_token", None)
    try:
        v = p.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return v or None


def _write_token(repo: SQLiteRepository, token: str) -> None:
    p = token_path(repo)
    if p is None:
        repo._shared_sales_token = token  # type: ignore[attr-defined]
        return
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, (token + "\n").encode("ascii"))
        os.fsync(fd)
    finally:
        os.close(fd)
    atomicfile.replace(tmp, p)


def forget_token(repo: SQLiteRepository) -> None:
    """A new anonymous id next time (Settings → Shared sales → New anonymous id)."""
    p = token_path(repo)
    if p is None:
        repo._shared_sales_token = None  # type: ignore[attr-defined]
        return
    try:
        p.unlink()
    except FileNotFoundError:
        pass


def upload_rows(repo: SQLiteRepository, now: int | None = None, days: int = DAYS) -> list[list]:
    """Exactly what an upload sends: [market, item_id, day, units, gross] per house, item and UTC day."""
    now = now or now_ms()
    since = (now // DAY_MS - days) * DAY_MS
    rows = repo.query(
        """SELECT market_id, item_id, occurred_at / ? AS day, SUM(quantity) AS units, SUM(gross) AS gross
           FROM auction_mail
           WHERE kind = 'sale' AND item_id > 0 AND quantity > 0 AND gross > 0 AND occurred_at >= ? AND occurred_at <= ?
             AND market_id IS NOT NULL
           GROUP BY market_id, item_id, day ORDER BY market_id, item_id, day""", (DAY_MS, since, now))
    return [[r["market_id"], int(r["item_id"]), int(r["day"]), int(r["units"]), int(r["gross"])]
            for r in rows if MARKET_RE.match(str(r["market_id"]))]


def preview(repo: SQLiteRepository, now: int | None = None) -> dict:
    """Exactly what an upload sends, plus item names for reading it in Settings (names are never sent)."""
    rows = upload_rows(repo, now)
    ids = sorted({r[1] for r in rows})
    names: dict[str, str] = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for r in repo.query(f"SELECT item_id, name FROM item WHERE item_id IN ({','.join('?' * len(chunk))})", tuple(chunk)):
            names[str(r["item_id"])] = r["name"]
    scans = [{"house": t["market"], "scan_at": t["observed_at"], "blizzard_at": t["blizzard_at"],
              "items": len(scan_rows(repo, t["batch_id"]))} for t in scans_to_send(repo, now)]
    return {"rows": rows, "names": names, "days": DAYS, "fields": ["house", "item id", "UTC day", "units sold", "gross copper"],
            "scans": scans, "scan_fields": ["item id", "lowest unit price", "units listed", "listings"]}


def _post(http: HttpClient, url: str, payload: dict, token: str | None = None) -> dict:
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
    return http.request("POST", url, headers=h, body=json.dumps(payload, separators=(",", ":")).encode("utf-8")).json()


def _register(repo: SQLiteRepository, http: HttpClient, base: str) -> str:
    doc = _post(http, base + "/v1/register", {})
    tok = str(doc.get("token") or "")
    if not re.match(r"^[0-9a-f-]{36}\.[0-9a-f]{64}$", tok):
        raise ValueError("the collector sent no usable token")
    _write_token(repo, tok)
    return tok


def upload(repo: SQLiteRepository, http: HttpClient, now: int | None = None) -> dict:
    """Send your sales of the last DAYS days (sharing on and a collector set); one re-registration on 401."""
    base = collector_url(repo)
    if not base:
        return {"state": "not set up"}
    if not sharing(repo):
        return {"state": "off"}
    rows = upload_rows(repo, now)
    if not rows:
        return {"state": "ok", "sent": 0, "note": "no sales in the last %d days" % DAYS}
    tok = _read_token(repo) or _register(repo, http, base)
    try:
        doc = _post(http, base + "/v1/sales", {"v": FORMAT, "rows": rows}, tok)
    except HttpError as e:
        if e.status != 401:
            raise
        tok = _register(repo, http, base)
        doc = _post(http, base + "/v1/sales", {"v": FORMAT, "rows": rows}, tok)
    return {"state": "ok", "sent": len(rows), "accepted": int(doc.get("accepted") or 0),
            "rejected": int(doc.get("rejected") or 0), "reasons": doc.get("reasons") or {}}


def markets_to_fetch(repo: SQLiteRepository) -> list[str]:
    from .own_sync import own_markets
    out = [m for m in own_markets(repo) if MARKET_RE.match(m)]
    if not out:                                      # no characters yet: the houses this database has data for
        out = [r["market_id"] for r in repo.query("SELECT market_id FROM market") if MARKET_RE.match(str(r["market_id"]))]
    return out


def download(repo: SQLiteRepository, http: HttpClient, now: int | None = None) -> dict:
    """The pooled totals of your houses into community_sales (each house's window replaced)."""
    now = now or now_ms()
    base = collector_url(repo)
    if not base:
        return {"state": "not set up"}
    if not using(repo):
        return {"state": "off"}
    got: dict[str, int] = {}
    errors: dict[str, str] = {}
    for mk in markets_to_fetch(repo):
        try:
            doc = http.get_json(f"{base}/v1/sales/{mk}", {"days": DAYS})
        except (HttpError, ValueError, OSError) as e:
            errors[mk] = str(e)[:160]
            continue
        rows = []
        for r in doc.get("rows") or []:
            try:
                item, day, contributors, units, med, lo, hi = r
                rows.append((mk, str(int(item)), int(day), int(contributors), int(units), int(med), int(lo), int(hi), now))
            except (TypeError, ValueError):
                continue
            if not (0 < rows[-1][4] <= 10_000_000 and 0 < rows[-1][5] <= 10_000_000_000 and rows[-1][3] >= 1):
                rows.pop()                                # out of range: never trust a value we can't check
        first = now // DAY_MS - int(doc.get("days") or DAYS)
        c = repo.conn
        c.execute("BEGIN IMMEDIATE")
        try:
            c.execute("DELETE FROM community_sales WHERE market_id=? AND day>=?", (mk, first))
            c.executemany("INSERT OR REPLACE INTO community_sales VALUES (?,?,?,?,?,?,?,?,?)", rows)
            c.commit()
        except Exception:
            c.rollback()
            raise
        got[mk] = len(rows)
    return {"state": "ok" if not errors else ("partial" if got else "error"), "rows": got, "errors": errors}


# ---- gap scans ---------------------------------------------------------------------------------------------

def _newest_blizzard(repo: SQLiteRepository, market_id: str) -> int:
    r = repo.one("SELECT MAX(observed_at) t FROM ingest_batch WHERE market_id=? AND source='blizzard_api' "
                 "AND status='ok'", (market_id,))
    return int(r["t"] or 0) if r else 0


def scans_to_send(repo: SQLiteRepository, now: int | None = None) -> list[dict]:
    """The gap scans an upload would send now: per house (not provisional), the complete addon scans of the last
    SCAN_MAX_AGE_MS taken GAP_MIN_MS or more after that house's newest Blizzard snapshot, newer than the last
    one sent, oldest first, at most SCAN_BATCHES_PER_CYCLE each."""
    now = now or now_ms()
    sent = repo.get_setting(SCAN_SENT, None) or {}
    out = []
    for m in repo.query("SELECT market_id FROM market WHERE provisional=0"):
        mk = str(m["market_id"])
        if not MARKET_RE.match(mk):
            continue
        bz = _newest_blizzard(repo, mk)
        since = max(now - SCAN_MAX_AGE_MS, int(sent.get(mk) or 0) + 1, bz + GAP_MIN_MS)
        for b in repo.query("""SELECT batch_id, observed_at FROM ingest_batch WHERE market_id=? AND source='addon'
                               AND complete=1 AND status='ok' AND observed_at>=? AND observed_at<=?
                               ORDER BY observed_at LIMIT ?""", (mk, since, now + 5 * 60_000, SCAN_BATCHES_PER_CYCLE)):
            out.append({"market": mk, "batch_id": int(b["batch_id"]), "observed_at": int(b["observed_at"]),
                        "blizzard_at": bz})
    return out


def scan_rows(repo: SQLiteRepository, batch_id: int) -> list[list[int]]:
    """[item_id, lowest unit price, units, listings] per plain item (variants are not pooled) of one scan."""
    rows = repo.query(
        """SELECT CAST(item_key AS INTEGER) item, MIN(unit_buyout) lo, SUM(quantity) units,
                  SUM(COALESCE(listing_count, 1)) listings
           FROM auction_observation WHERE batch_id=? AND unit_buyout > 0 AND quantity > 0
             AND item_key NOT GLOB '*[^0-9]*' AND item_key <> ''
           GROUP BY item_key ORDER BY units DESC LIMIT ?""", (batch_id, SCAN_MAX_ROWS))
    out = []
    for r in rows:
        units, listings = int(r["units"]), int(r["listings"])
        if r["item"] and units >= 1:
            out.append([int(r["item"]), int(r["lo"]), units, max(1, min(listings, units))])
    return out


def upload_scans(repo: SQLiteRepository, http: HttpClient, now: int | None = None) -> dict:
    """Send the gap scans (sharing gap scans on and a collector set); one re-registration on 401."""
    now = now or now_ms()
    base = collector_url(repo)
    if not base:
        return {"state": "not set up"}
    if not sharing_scans(repo):
        return {"state": "off"}
    todo = scans_to_send(repo, now)
    if not todo:
        return {"state": "ok", "sent": 0, "note": "no addon scan in a gap between Blizzard updates"}
    sent = dict(repo.get_setting(SCAN_SENT, None) or {})
    tok = _read_token(repo) or _register(repo, http, base)
    done, accepted, refused = 0, 0, {}
    for t in todo:
        payload = {"v": FORMAT, "market": t["market"], "observed_at": t["observed_at"], "blizzard_at": t["blizzard_at"],
                   "rows": scan_rows(repo, t["batch_id"])}
        try:
            try:
                doc = _post(http, base + "/v1/scans", payload, tok)
            except HttpError as e:
                if e.status != 401:
                    raise
                tok = _register(repo, http, base)
                doc = _post(http, base + "/v1/scans", payload, tok)
            accepted += int(doc.get("accepted") or 0)
            done += 1
        except HttpError as e:
            if e.status not in (400, 409):               # 409: another player reported a newer Blizzard update
                raise
            refused[t["market"]] = "not in a gap" if e.status == 409 else "refused"
        sent[t["market"]] = max(int(sent.get(t["market"]) or 0), t["observed_at"])
    repo.set_setting(SCAN_SENT, sent)
    out = {"state": "ok", "sent": done, "accepted": accepted}
    if refused:
        out["refused"] = refused
    return out


def download_scans(repo: SQLiteRepository, http: HttpClient, now: int | None = None) -> dict:
    """Other players' gap scans of your houses into community_scan (each house's rows replaced)."""
    now = now or now_ms()
    base = collector_url(repo)
    if not base:
        return {"state": "not set up"}
    if not using(repo):
        return {"state": "off"}
    got: dict[str, int] = {}
    errors: dict[str, str] = {}
    for mk in markets_to_fetch(repo):
        try:
            doc = http.get_json(f"{base}/v1/scans/{mk}")
        except (HttpError, ValueError, OSError) as e:
            errors[mk] = str(e)[:160]
            continue
        try:
            bz = max(0, int(doc.get("blizzard_at") or 0))
        except (TypeError, ValueError):
            bz = 0
        rows = []
        for r in doc.get("rows") or []:
            try:
                item, at, contributors, med, lo, hi, units = r
                row = (mk, str(int(item)), int(at), int(contributors), int(med), int(lo), int(hi), int(units), bz, now)
            except (TypeError, ValueError):
                continue
            if (0 < row[5] <= row[4] <= row[6] <= 10_000_000_000 and row[3] >= 1 and 0 < row[7] <= 10_000_000
                    and now - SCAN_SHOW_MS <= row[2] <= now + 5 * 60_000):
                rows.append(row)                         # out of range: never trust a value we can't check
        c = repo.conn
        c.execute("BEGIN IMMEDIATE")
        try:
            c.execute("DELETE FROM community_scan WHERE market_id=?", (mk,))
            c.executemany("INSERT OR REPLACE INTO community_scan VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
            c.commit()
        except Exception:
            c.rollback()
            raise
        got[mk] = len(rows)
    return {"state": "ok" if not errors else ("partial" if got else "error"), "rows": got, "errors": errors}


def item_scan(repo: SQLiteRepository, market_id: str, item_key: str, newest_own: int | None,
              now: int | None = None) -> dict | None:
    """Other players' newest gap scan of one item, when it is newer than `newest_own` (your newest data of the
    item at that house) and at most SCAN_SHOW_MS old; else None."""
    now = now or now_ms()
    base = str(item_key).split(":")[0].split("|")[0]
    r = repo.one("""SELECT observed_at, contributors, median_unit, low_unit, high_unit, units, blizzard_at
                    FROM community_scan WHERE market_id=? AND item_key=?""", (market_id, base))
    if not r or r["observed_at"] < now - SCAN_SHOW_MS or (newest_own and r["observed_at"] <= newest_own):
        return None
    return {**dict(r), "age_min": max(0, round((now - r["observed_at"]) / 60_000)),
            "note": "lowest price other Gold Intel players' addon scans saw between Blizzard updates (median of "
                    "%d player%s); newer than your data, never used in place of it" % (r["contributors"],
                                                                                     "" if r["contributors"] == 1 else "s")}


def scans_for(repo: SQLiteRepository, market_id: str, now: int | None = None) -> dict[str, dict]:
    """item_key -> the shown fields of the house's pooled gap scans (at most SCAN_SHOW_MS old)."""
    now = now or now_ms()
    return {r["item_key"]: dict(r) for r in repo.query(
        """SELECT item_key, observed_at, contributors, median_unit, units FROM community_scan
           WHERE market_id=? AND observed_at>=?""", (market_id, now - SCAN_SHOW_MS))}


def run_once(repo: SQLiteRepository, http: HttpClient | None = None, now: int | None = None,
             sales: bool = True) -> dict:
    """One cycle: gap scans (upload if sharing them, then download if using); with `sales`, the hourly sales
    upload and download too. Recorded in settings shared_sales.scan_state and shared_sales.state."""
    now = now or now_ms()
    http = http or HttpClient(timeout=30, retries=1)
    out: dict = {"at": now}
    scans: dict = {"at": now}
    with _lock:
        steps = [("upload", upload, out), ("download", download, out)] if sales else []
        steps += [("upload", upload_scans, scans), ("download", download_scans, scans)]
        for name, fn, into in steps:
            try:
                into[name] = fn(repo, http, now)
            except Exception as e:  # noqa: BLE001 - a failed cycle is recorded, never raised
                into[name] = {"state": "error", "error": str(e)[:200]}
    if sales:
        repo.set_setting(STATE, out)
    repo.set_setting(SCAN_STATE, scans)
    return {**out, "scans": scans} if sales else {"at": now, "scans": scans}


def sales_due(repo: SQLiteRepository, now: int | None = None) -> bool:
    now = now or now_ms()
    last = int((repo.get_setting(STATE, None) or {}).get("at") or 0)
    return last > now + 300_000 or now - last >= SALES_EVERY_MS - 60_000


def status(repo: SQLiteRepository) -> dict:
    st = repo.get_setting(STATE, None) or {}
    n = repo.one("SELECT COUNT(*) n, MAX(fetched_at) t FROM community_sales")
    sc = repo.one("SELECT COUNT(*) n, MAX(observed_at) t FROM community_scan")
    return {"url": collector_url(repo), "default_url": DEFAULT_URL, "url_from_env": os.environ.get("GOLDINTEL_SHARED_SALES_URL") is not None,
            "share": sharing(repo), "share_scans": sharing_scans(repo), "use": using(repo), "registered": bool(_read_token(repo)),
            "scans": {"last": repo.get_setting(SCAN_STATE, None) or {}, "rows": int(sc["n"] or 0) if sc else 0,
                      "newest_at": sc["t"] if sc else None, "would_send": len(scans_to_send(repo)),
                      "gap_min": GAP_MIN_MS // 60_000},
            "would_send": len(upload_rows(repo)), "last": st, "rows": int(n["n"] or 0) if n else 0,
            "fetched_at": n["t"] if n else None, "days": DAYS}


def item_sales(repo: SQLiteRepository, market_id: str, item_key: str, now: int | None = None, days: int = DAYS) -> dict | None:
    """Pooled sales of one item at one house over the last `days` days, or None when none were published."""
    now = now or now_ms()
    base = str(item_key).split(":")[0]
    rows = repo.query("""SELECT day, contributors, units, median_unit, low_unit, high_unit FROM community_sales
                         WHERE market_id=? AND item_key=? AND day>=? ORDER BY day""", (market_id, base, now // DAY_MS - days))
    if not rows:
        return None
    units = sum(r["units"] for r in rows)
    meds = sorted(r["median_unit"] for r in rows)
    mid = meds[len(meds) // 2] if len(meds) % 2 else (meds[len(meds) // 2 - 1] + meds[len(meds) // 2]) // 2
    return {"days_with_sales": len(rows), "window_days": days, "units": units, "units_per_day": round(units / days, 2),
            "median_unit": mid, "max_contributors": max(r["contributors"] for r in rows),
            "days": [dict(r) for r in rows], "note": "sold by other Gold Intel users who share sales: a floor of the "
            "market's sales, not its total; price = median of each seller's average"}


def items_view(repo: SQLiteRepository, market_id: str, days: int = DAYS, now: int | None = None) -> dict:
    """The Shared Sales page: every item other players' pooled sales show at one house over `days` days, with
    what you sold of it yourself, its current price and any newer gap scan. Units are a floor of the market's
    sales (only sharers count); prices are the median of each day's median seller average."""
    now = now or now_ms()
    days = max(1, min(int(days), DAYS))
    today = now // DAY_MS
    from_day = today - days
    per: dict[str, dict] = {}
    for r in repo.query("""SELECT item_key, day, contributors, units, median_unit, low_unit, high_unit
                           FROM community_sales WHERE market_id=? AND day>=? ORDER BY item_key, day""",
                        (market_id, from_day)):
        e = per.setdefault(r["item_key"], {"item_key": r["item_key"], "units": 0, "meds": [], "low": None, "high": None,
                                           "sellers": 0, "days_with_sales": 0, "last_day": 0, "daily": []})
        e["units"] += r["units"]
        e["meds"].append(r["median_unit"])
        e["low"] = r["low_unit"] if e["low"] is None else min(e["low"], r["low_unit"])
        e["high"] = r["high_unit"] if e["high"] is None else max(e["high"], r["high_unit"])
        e["sellers"] = max(e["sellers"], r["contributors"])
        e["days_with_sales"] += 1
        e["last_day"] = max(e["last_day"], r["day"])
        e["daily"].append([r["day"], r["units"], r["median_unit"]])
    keys = list(per)
    names: dict[int, dict] = {}
    mine: dict[int, int] = {}
    price: dict[str, dict] = {}
    for i in range(0, len(keys), 500):
        ch = keys[i:i + 500]
        ids = [int(k) for k in ch if k.isdigit()]
        if ids:
            ph = ",".join("?" * len(ids))
            for r in repo.query(f"SELECT item_id, name, quality FROM item WHERE item_id IN ({ph})", tuple(ids)):
                names[r["item_id"]] = dict(r)
            for r in repo.query(f"""SELECT item_id, SUM(quantity) u FROM auction_mail WHERE kind='sale' AND market_id=?
                                    AND occurred_at>=? AND item_id IN ({ph}) GROUP BY item_id""",
                                (market_id, from_day * DAY_MS, *ids)):
                mine[r["item_id"]] = int(r["u"] or 0)
        ph = ",".join("?" * len(ch))
        for r in repo.query(f"""SELECT p.item_key, p.day, p.min_unit, p.market_value FROM price_daily p
                                JOIN (SELECT item_key, MAX(day) d FROM price_daily WHERE market_id=? AND day>=? AND
                                      item_key IN ({ph}) GROUP BY item_key) x ON x.item_key=p.item_key AND x.d=p.day
                                WHERE p.market_id=?""", (market_id, today - 3, *ch, market_id)):
            price[r["item_key"]] = dict(r)
    scans = scans_for(repo, market_id, now)
    rows = []
    for k, e in per.items():
        meds = sorted(e.pop("meds"))
        n = len(meds)
        med = meds[n // 2] if n % 2 else (meds[n // 2 - 1] + meds[n // 2]) // 2
        nm = names.get(int(k)) if k.isdigit() else None
        pr = price.get(k) or {}
        sc = scans.get(k)
        rows.append({**e, "item_id": int(k) if k.isdigit() else None, "name": nm and nm["name"],
                     "quality": nm and nm["quality"], "units_per_day": round(e["units"] / days, 2),
                     "median_unit": med, "gross": e["units"] * med,
                     "mine": mine.get(int(k), 0) if k.isdigit() else 0,
                     "market_value": pr.get("market_value"), "cheapest": pr.get("min_unit"),
                     "scan": {"unit": sc["median_unit"], "at": sc["observed_at"], "players": sc["contributors"]} if sc else None})
    rows.sort(key=lambda r: (-r["gross"], -r["units"]))
    st = status(repo)
    return {"market_id": market_id, "days": days, "window_options": [d for d in (1, 3, 7, DAYS) if d <= DAYS],
            "rows": rows, "items": len(rows), "units": sum(r["units"] for r in rows),
            "gross": sum(r["gross"] for r in rows), "sellers": max((r["sellers"] for r in rows), default=0),
            "fetched_at": st["fetched_at"], "use": st["use"], "share": st["share"], "url": st["url"],
            "min_contributors_note": "an item shows only once at least 2 different players shared a sale of it that day",
            "note": "Units are what sharing players sold: a floor of the market's sales, not its total. Price is the "
                    "median of each day's median seller average."}


class SharedSalesWorker:
    def __init__(self, db_path: str, every_s: float = SCAN_EVERY_S, first_delay_s: float = 90) -> None:
        self.db_path, self.every_s, self.first_delay_s = db_path, every_s, first_delay_s
        self._wake = threading.Event()
        self._force_sales = False

    def trigger(self, sales: bool = True) -> None:
        """Run a cycle now: with `sales` (Settings), the sales part too; without (a new addon scan), gap scans only."""
        self._force_sales = self._force_sales or sales
        self._wake.set()

    def start(self) -> threading.Thread:
        from .. import supervisor

        def once() -> None:
            repo = SQLiteRepository(self.db_path)
            try:
                if collector_url(repo) and (sharing(repo) or sharing_scans(repo) or using(repo)):
                    due, self._force_sales = self._force_sales or sales_due(repo), False
                    r = run_once(repo, sales=due)
                    if due:
                        log.info("shared sales: upload %s, download %s", r.get("upload", {}).get("state"),
                                 r.get("download", {}).get("state"))
            finally:
                repo.close()

        def loop(w: "supervisor.Worker") -> None:
            self._wake.wait(self.first_delay_s)
            while True:
                self._wake.clear()
                w.run(once)
                w.sleep(self.every_s, self._wake)

        return supervisor.spawn("shared_sales", loop)
