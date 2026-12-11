"""The sales-rate fusion filter in SHADOW mode (market/fusion.py; docs/SALES_FUSION.md "Shadow-mode plan").

The fused estimate is computed beside the current demand model and changes NO live number: nothing here is read by
sizing, rankings, expiry, the board, the in-game data file or any other calculation. It is shown on the Scorecard
("Sales-rate fusion (shadow)", GET /api/demand/fused) and, only with the setting `demand.fusion_shadow` on, attached
as a separate `fused` key to the item page's and the item signals' demand estimate (attach_fused), after everything
else is computed.

A run costs about 10 s for 40,000 items (pure Python), so it is never computed inside a request:
  * the route asks for it (request()) and answers {status: "building"} while the background pre-build builds it
    (workers/prebuild.run(fusion=...), on the cache warmer, in its low-priority child process when the app runs one;
    a small background thread when the warmer is off);
  * the result is kept per market and window in `opportunity_snapshot` (the store of the other kept results, rows of
    its own: key "fusion_shadow|{days, market_id}", written and read only here), keyed on the demand data stamp (the market's
    newest paired snapshot, the newest demand row, your sale mails, the shared sales, the UTC day) and the external
    stamp (the last TSM / Umbral import and the house area read, None while every source is off);
  * a kept result whose key is no longer current is still served, with its age and `stale: true`, while a rebuild is
    queued.
At most LIMIT_MAX items (the top by estimated sales) are fused per market; the route's `limit` trims the list served.
Every number is an ESTIMATE (evidence class "estimate"), never a guarantee.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Callable

log = logging.getLogger("goldintel.fusion_shadow")

NAME = "fusion_shadow"                 # the kept row's key prefix in opportunity_snapshot
SETTING = "demand.fusion_shadow"       # default off: attach `fused` to the item demand payloads
DAYS = 14                              # the window the demand model uses (and the attached `fused` reads)
DAYS_RANGE = (7, 30)
LIMIT_MAX = 5000                       # items fused per market (top by estimated sales)
LIMIT_DEFAULT = 500                    # items the route serves without ?limit=
REQUEST_KEEP_S = 3600.0                # a market the Scorecard asked for is kept current for this long
STALE_DATA_MS = 12 * 3_600_000         # the newest paired snapshot older than this: the panel says "stale"
FUSED_KEYS = ("units_per_day", "lo80", "hi80", "label", "label_ranking", "weights", "constraints", "notes")

_LOCK = threading.Lock()
REQUESTED: dict[tuple[str, int], float] = {}       # (market, days) -> monotonic time the route last asked
ERRORS: dict[tuple[str, int], dict] = {}           # (market, days) -> {error, at} of the last failed build
# Called when the route asks for a build (api/server registers the warmer's poke, or a background thread).
KICK: list[Callable[[], None]] = []
_MEMO: dict[tuple, dict] = {}                      # (database, row key, built_at) -> the parsed kept result


# ── what a result depends on ─────────────────────────────────────────────────────────────────────────────────
def house_area_for(repo, market_id: str) -> str | None:
    """The Umbral house area fusion reads (us:house:113), only when a source is on and not inside own_only()
    (external_read.config reads every source as off there); None otherwise."""
    from ..sources import external_read as xr
    if xr.suppressed() or not xr.config(repo)["any"]:
        return None
    h = xr.market_house(repo, market_id)
    return xr.house_area(*h) if h else None


def inputs_key(repo, market_id: str, now: int) -> dict:
    """{demand: [...], xs: [...]}: the demand data stamp and the external stamp of a market's fusion run."""
    from ..market.history import epoch_day
    from ..sources import external_read as xr

    def one(sql: str, args: tuple = ()) -> Any:
        try:
            r = repo.one(sql, args)
        except Exception:  # noqa: BLE001 - a table missing on an older database: part of the key as None
            return None
        return r["v"] if r else None
    demand = [epoch_day(now),
              one("SELECT MAX(batch_id) v FROM ingest_batch WHERE market_id=? AND demand2_prev IS NOT NULL", (market_id,)),
              one("SELECT MAX(rowid) v FROM demand2_daily"),
              one("SELECT COUNT(*) || ':' || IFNULL(MAX(rowid), 0) v FROM auction_mail"),
              one("SELECT MAX(rowid) v FROM community_sales")]
    area = house_area_for(repo, market_id)
    xs = [xr.config(repo)["stamp"] if area else None, area]
    return {"demand": demand, "xs": xs}


def data_as_of(repo, market_id: str) -> int | None:
    """When the newest snapshot the demand rows were paired from was taken (ms), or None."""
    try:
        r = repo.one("SELECT MAX(observed_at) t FROM ingest_batch WHERE market_id=? AND demand2_prev IS NOT NULL "
                     "AND demand2_prev >= 0", (market_id,))
    except Exception:  # noqa: BLE001
        return None
    return int(r["t"]) if r and r["t"] else None


def _args(market_id: str, days: int) -> dict:
    return {"market_id": market_id, "days": int(days)}


def row_key(market_id: str, days: int) -> str:
    """The opportunity_snapshot key of one market's run (never a board's key: those are bare market ids)."""
    return NAME + "|" + json.dumps(_args(market_id, days), sort_keys=True, separators=(",", ":"))


def _save(repo, market_id: str, days: int, result: dict, key: dict, built_at: int) -> bool:
    """Keep one run (replacing the previous one). False when it is not plain JSON (NaN, a set...)."""
    try:
        body = json.dumps(result, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        return False
    c = repo.conn
    c.execute("BEGIN IMMEDIATE")
    try:
        c.execute("INSERT OR REPLACE INTO opportunity_snapshot (market_id, built_at, data_key, body) VALUES (?,?,?,?)",
                  (row_key(market_id, days), int(built_at), json.dumps({"data_key": key}), body))
        c.commit()
    except Exception:
        c.rollback()
        raise
    return True


def enabled(repo) -> bool:
    """The `demand.fusion_shadow` setting (default off)."""
    try:
        return repo.get_setting(SETTING) is True
    except Exception:  # noqa: BLE001
        return False


# ── the switch rule (docs/SALES_FUSION.md) ───────────────────────────────────────────────────────────────────
def switch_verdict(meta: dict) -> dict:
    """The switch rule's verdict for the app. It needs held-out weeks of your own realised sales evaluated against
    both models; the app does not run that evaluation (tools/fusion_backtest.py does, on synthetic data), so the
    verdict is "stay_shadow" with the reason, never a switch."""
    from ..market import fusion
    own = ((meta or {}).get("rows") or {}).get("own_sales") or 0
    v = fusion.switch_rule([])
    if own:
        v["reasons"] = [f"{own} own sale mail(s) in the window, but the held-out evaluation on your own weekly sales is "
                        "not run in the app yet (tools/fusion_backtest.py runs it on synthetic houses)"]
    v["rule"] = ("fused MAE lower with a 95% block-bootstrap interval excluding 0, and 80% coverage in 0.7-0.9, on "
                 "held-out weeks of your own realised sales")
    return v


# ── the build (background only) ──────────────────────────────────────────────────────────────────────────────
def compute(repo, market_id: str, days: int, now: int, key: dict | None = None) -> dict:
    """One fusion run of a market (fusion.shadow_run on the repository's connection, read only), shaped for the
    store. Seconds on a big house: call it from the background pre-build, never from a request."""
    from ..market import fusion
    from ..market.history import epoch_day
    from ..sources.external_read import credits_for
    key = key or inputs_key(repo, market_id, now)
    area = key["xs"][1]
    t0 = time.monotonic()
    res = fusion.shadow_run(repo.conn, market_id, epoch_day(now), days, LIMIT_MAX, area)
    summ = res["summary"]
    tsm_used = bool(((summ.get("inputs") or {}).get("rows") or {}).get("tsm_house"))
    return {"market_id": market_id, "days": days, "summary": summ, "house": summ.get("house"),
            "items": res["items"], "switch_rule": switch_verdict(summ.get("inputs") or {}),
            "credits": credits_for(["umbral"]) if tsm_used else [], "tsm_used": tsm_used, "house_area": area,
            "evidence_class": "estimate", "shadow": True, "key": key, "data_as_of": data_as_of(repo, market_id),
            "build_s": round(time.monotonic() - t0, 2)}


def build(repo, market_id: str, days: int, now: int) -> dict:
    """Compute and keep one market's run (a background write turn). Returns {ok, s, kept} or {error}."""
    from .. import writer
    key = inputs_key(repo, market_id, now)
    try:
        out = compute(repo, market_id, days, now, key)
    except Exception as e:  # noqa: BLE001 - reported on the panel, never a guess
        log.warning("fusion shadow %s (%s days) failed: %s", market_id, days, e)
        return {"error": f"{type(e).__name__}: {e}"}
    with writer.background("fusion_shadow", conn=repo.conn):
        kept = _save(repo, market_id, days, out, key, now)
    if not kept:
        return {"error": "the result could not be stored (not plain JSON)"}
    return {"ok": True, "kept": True, "s": out["build_s"], "items": len(out["items"])}


def build_many(repo, wanted: list[tuple[str, int]], now: int) -> dict:
    """build() for each (market, days); a report keyed "market@days"."""
    out = {}
    for m, d in wanted:
        out[f"{m}@{d}"] = build(repo, m, int(d), now)
    return out


def after_build(report: dict | None) -> bool:
    """Record a build report (from this process or the pre-build child): errors for the route, queued entries done.
    True when something was kept."""
    kept = False
    with _LOCK:
        for k, r in (report or {}).items():
            m, _, d = k.rpartition("@")
            try:
                key = (m, int(d))
            except ValueError:
                continue
            if isinstance(r, dict) and r.get("error"):
                ERRORS[key] = {"error": str(r["error"]), "at": int(time.time() * 1000)}
            else:
                ERRORS.pop(key, None)
                kept = kept or bool(isinstance(r, dict) and r.get("kept"))
    return kept


# ── what is due ─────────────────────────────────────────────────────────────────────────────────────────────
def request(market_id: str, days: int) -> None:
    """The route asked for this market and window: keep it current for REQUEST_KEEP_S and wake the builder."""
    with _LOCK:
        REQUESTED[(market_id, int(days))] = time.monotonic()
        while len(REQUESTED) > 64:
            REQUESTED.pop(min(REQUESTED, key=REQUESTED.__getitem__))
    for fn in list(KICK):
        try:
            fn()
        except Exception as e:  # noqa: BLE001 - the next warmer run picks it up
            log.debug("fusion shadow: kick failed: %s", e)


def _wanted(svc, now: int, markets: Callable | None = None) -> list[tuple[str, int]]:
    mono = time.monotonic()
    with _LOCK:
        for k in [k for k, t in REQUESTED.items() if mono - t > REQUEST_KEEP_S]:
            REQUESTED.pop(k, None)
        out = list(REQUESTED)
    if enabled(svc.repo):            # the attached `fused` reads the default window of the houses the pre-build keeps
        try:
            ms = markets(svc, now) if markets is not None else [svc.default_market()]
            out += [(m, DAYS) for m in ms if m and (m, DAYS) not in out]
        except Exception as e:  # noqa: BLE001
            log.debug("fusion shadow: markets: %s", e)
    return out


def due(svc, now: int, markets: Callable | None = None) -> list[tuple[str, int]]:
    """The (market, days) whose kept run is missing or no longer current (data or external stamp changed).
    `markets(svc, now)`: the houses the pre-build keeps (workers/prebuild.markets; the default market without it)."""
    out = []
    for m, d in _wanted(svc, now, markets):
        meta = _meta(svc.repo, m, d)
        if meta is None or _norm(meta.get("data_key")) != _norm(inputs_key(svc.repo, m, now)):
            out.append((m, d))
    return out


def _norm(x: Any) -> Any:
    return json.loads(json.dumps(x, default=str))


def _meta(repo, market_id: str, days: int) -> dict | None:
    """The kept run's built_at and data_key, without reading its body."""
    try:
        r = repo.one("SELECT built_at, data_key FROM opportunity_snapshot WHERE market_id=?", (row_key(market_id, days),))
        m = json.loads(r["data_key"] or "{}") if r else None
    except Exception:  # noqa: BLE001 - before migration 14, or an unreadable row: not kept
        return None
    return {**m, "built_at": int(r["built_at"])} if isinstance(m, dict) else None


# ── reading ────────────────────────────────────────────────────────────────────────────────────────────────
def load(repo, market_id: str, days: int) -> dict | None:
    """The kept run (parsed once per build in this process), or None."""
    key = row_key(market_id, days)
    try:
        r = repo.one("SELECT built_at FROM opportunity_snapshot WHERE market_id=?", (key,))
    except Exception:  # noqa: BLE001 - before migration 14
        return None
    if not r:
        return None
    mk = (getattr(repo, "cache_id", id(repo)), key, int(r["built_at"]))
    hit = _MEMO.get(mk)
    if hit is not None:
        return hit
    row = repo.one("SELECT built_at, body FROM opportunity_snapshot WHERE market_id=?", (key,))
    if not row:
        return None
    try:
        out = json.loads(row["body"])
    except ValueError:
        return None
    out["built_at"] = int(row["built_at"])
    out["_by_key"] = {it["item_key"]: it for it in out.get("items") or []}
    with _LOCK:
        for k in [k for k in _MEMO if k[:2] == mk[:2]]:
            _MEMO.pop(k, None)
        if len(_MEMO) > 8:
            _MEMO.clear()
        _MEMO[mk] = out
    return out


def view(repo, market_id: str, days: int, limit: int, now: int, names=None) -> dict:
    """GET /api/demand/fused: the kept run trimmed to `limit` items, with its age; {status: "building"} while none
    is kept (a build is requested); {status: "error"} when the last build failed and none is kept. Never computes
    the run here."""
    k = (market_id, int(days))
    res = load(repo, market_id, days)
    current = res is not None and _norm(res.get("key")) == _norm(inputs_key(repo, market_id, now))
    if not current:
        request(market_id, days)
    else:
        with _LOCK:
            REQUESTED[k] = time.monotonic()           # keep it current while the Scorecard looks at it
    err = ERRORS.get(k)
    base = {"market_id": market_id, "days": int(days), "limit": int(limit), "shadow": True,
            "evidence_class": "estimate",
            "meaning": "Shadow: computed beside the current estimate for comparison only. No number Gold Intel uses "
                       "(sizing, rankings, days to sell, the in-game file) reads it."}
    if res is None:
        if err:
            return {**base, "status": "error", "error": err["error"], "failed_at": err["at"]}
        return {**base, "status": "building"}
    items = res.get("items") or []
    shown = items[:max(1, int(limit))]
    nm = names([it["item_key"] for it in shown]) if names else {}
    asof = res.get("data_as_of")
    return {**base, "status": "ready", "built_at": res["built_at"], "age_s": max(0, (now - res["built_at"]) // 1000),
            "stale": not current, "rebuilding": not current and not err, "error": err["error"] if err and not current else None,
            "data_as_of": asof, "data_stale": bool(asof and now - asof > STALE_DATA_MS),
            "summary": {k: v for k, v in (res.get("summary") or {}).items() if k != "house"}, "house": res.get("house"), "switch_rule": res.get("switch_rule"),
            "credits": res.get("credits") or [], "tsm_used": bool(res.get("tsm_used")), "house_area": res.get("house_area"),
            "items_total": len(items), "build_s": res.get("build_s"),
            "items": [{**it, "name": nm.get(it["item_key"])} for it in shown]}


def attach_fused(repo, market_id: str, item_key: str, demand: dict | None) -> dict | None:
    """A copy of `demand` with `fused` added from the kept run of the default window, ONLY with the setting on and
    the item in the run; `demand` itself otherwise (never changed in place: nothing upstream sees the key). With the
    setting on and no kept run, a build is requested. Shadow: no caller may read `fused` for a calculation."""
    if not isinstance(demand, dict) or not enabled(repo):
        return demand
    try:
        res = load(repo, market_id, DAYS)
        if res is None:
            request(market_id, DAYS)
            return demand
        it = (res.get("_by_key") or {}).get(str(item_key))
        if not it:
            return demand
        f = it.get("fused") or {}
        return {**demand, "fused": {**{k: f.get(k) for k in FUSED_KEYS}, "shadow": True, "evidence_class": "estimate",
                                    "built_at": res.get("built_at"), "credits": res.get("credits") or []}}
    except Exception as e:  # noqa: BLE001 - extra context only: the page never fails for it
        log.debug("fusion shadow: attach skipped (%s)", e)
        return demand


# ── a background builder when the cache warmer is off ────────────────────────────────────────────────────────
class ThreadBuilder:
    """Builds what is due on a daemon thread of its own connection (one run at a time). Used only when the cache
    warmer (which runs the pre-build) is off."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._running = threading.Lock()

    def kick(self) -> None:
        if not self._running.acquire(blocking=False):
            return
        threading.Thread(target=self._run, name="goldintel-fusion", daemon=True).start()

    def _run(self) -> None:
        from ..db.repository import SQLiteRepository
        from . import Services
        try:
            repo = SQLiteRepository(self.db_path)
            try:
                svc = Services(repo)
                now = int(svc.clock())
                after_build(build_many(repo, due(svc, now), now))
            finally:
                repo.close()
        except Exception as e:  # noqa: BLE001
            log.warning("fusion shadow background build failed: %s", e)
        finally:
            self._running.release()
