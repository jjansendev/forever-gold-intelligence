"""Shared sales (opt-in): pooled auction sales from every Gold Intel user who turns sharing on.

Blizzard's API shows what is listed, never what sold; each player only learns their own sales, from auction
mail. With "Share my sales" on, the app sends the collector (collector/ in this repo: a Cloudflare Worker)
one row per house, item and UTC day of the last DAYS days: units sold and gross copper (auction_mail rows of
kind 'sale'). Nothing else: no character, no buyer, no gold, no time of day. The collector publishes a house,
item and day only when MIN_CONTRIBUTORS (2, collector/wrangler.toml) different installs sold it; with only two
sharers, each can work out the other's sales for that item and day. "Use shared sales" (on) downloads those totals hourly for your houses into community_sales.

What a published row means: `units` is what the contributors sold together, a floor of the market's sales
(not its total); `median_unit` is the median of the contributors' own average prices (one vote each).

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
    return {"rows": rows, "names": names, "days": DAYS, "fields": ["house", "item id", "UTC day", "units sold", "gross copper"]}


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


def run_once(repo: SQLiteRepository, http: HttpClient | None = None, now: int | None = None) -> dict:
    """One hourly cycle: upload (if sharing), then download (if using). Recorded in setting shared_sales.state."""
    now = now or now_ms()
    http = http or HttpClient(timeout=30, retries=1)
    out: dict = {"at": now}
    with _lock:
        for name, fn in (("upload", upload), ("download", download)):
            try:
                out[name] = fn(repo, http, now)
            except Exception as e:  # noqa: BLE001 - a failed cycle is recorded, never raised
                out[name] = {"state": "error", "error": str(e)[:200]}
    repo.set_setting(STATE, out)
    return out


def status(repo: SQLiteRepository) -> dict:
    st = repo.get_setting(STATE, None) or {}
    n = repo.one("SELECT COUNT(*) n, MAX(fetched_at) t FROM community_sales")
    return {"url": collector_url(repo), "default_url": DEFAULT_URL, "url_from_env": os.environ.get("GOLDINTEL_SHARED_SALES_URL") is not None,
            "share": sharing(repo), "use": using(repo), "registered": bool(_read_token(repo)),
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


class SharedSalesWorker:
    def __init__(self, db_path: str, every_s: float = 3600, first_delay_s: float = 90) -> None:
        self.db_path, self.every_s, self.first_delay_s = db_path, every_s, first_delay_s
        self._wake = threading.Event()

    def trigger(self) -> None:
        self._wake.set()

    def start(self) -> threading.Thread:
        from .. import supervisor

        def once() -> None:
            repo = SQLiteRepository(self.db_path)
            try:
                if collector_url(repo) and (sharing(repo) or using(repo)):
                    r = run_once(repo)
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
