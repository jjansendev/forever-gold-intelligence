"""In-game "My auctions & trackers" tab (P5-05; contract: docs/INGAME_TABS.md; Lua: addon/GoldIntel/TabAuctions.lua).

What the dashboard shows on My Auctions, Sales (the Ledger's auction mail), the Flip and Craft
Trackers and the Watchlist, from the same service calls, so the same id has the same numbers in both
UIs:

  mine   svc.my_auctions()            every character's auctions as the addon last saw them: undercut,
                                      pays after the cut, paid each, expected profit (sold first: actual)
  sales  svc.sales(30)                per item: sold, expired, cancelled, sell-through, net (from mail)
  hist   svc.sales(30)["recent"]      the auction mail one by one: sold / expired / cancelled / bought
  track  flipping.tracker.track(60), crafting.tracker.track(60)
                                      per item: realised profit (units) next to the open stock's
                                      expected profit (projected: usual price after the cut)
  de     disenchanting.tracker.track(60)
                                      per disenchanted item: count, cost basis, materials, realised value
                                      (sold) next to projected (unsold at the sell quote, with its trust)
  watch  the /api/watchlist rows      value now (HistoryService.live_price), with its trust

The addon adds what it sees live at the AH (your auctions this visit, fresh prices, mail read since
the app built this) and labels each row by its source.

Requests from the game: watch / unwatch an item and take units off a tracker. The tab queues them in
GoldIntelDB.tabReq; the importer passes them to apply_requests (one small hook in importer.py) and the
keys applied come back here as `done`, so the addon drops them from its queue. Each request applies
once (by its key) however often the same SavedVariables file is imported.
"""
from __future__ import annotations

import logging

NAME = "auctions"
VERSION = 1
BUDGET = 48 * 1024
LIMIT_MINE = 50
LIMIT_SALES = 30
LIMIT_HIST = 30
LIMIT_TRACK = 30
LIMIT_WATCH = 40
LIMIT_DE = 30
SALES_DAYS = 30           # the dashboard's /api/sales default (Ledger page)
TRACK_DAYS = 60           # the Flip / Craft Tracker pages' default

DONE_KEY = "ingame.auctions.done"     # request keys already applied: [[key, applied_at ms, account], ...]
DONE_KEEP = 300                       # per WoW account (GB-075: one account's requests never evict another's)
DONE_EXPORT = 100                     # per WoW account in the data file
DONE_EXPORT_MAX = 400                 # all accounts together
MAX_REQUESTS = 200                    # per import

log = logging.getLogger("goldintel.ingame.auctions")


def _s(ms):
    """ms -> unix seconds (the file's times), None stays None."""
    return int(ms) // 1000 if ms else None


def _kind_of(ctx, market_id):
    """horde | alliance | neutral for a market id: the house it is in the file, else its name or faction."""
    if not market_id:
        return None
    for k, m in ctx.houses.items():
        if m == market_id:
            return k
    tail = market_id.rsplit(".", 1)[-1]
    if tail in ("horde", "alliance", "neutral"):
        return tail
    mk = ctx.svc.repo.get_market(market_id)
    if mk is None:
        return None
    if getattr(mk, "house_type", None) == "neutral":
        return "neutral"
    f = getattr(mk, "faction", None)
    return f if f in ("horde", "alliance", "neutral") else None


def _clean(d: dict) -> dict:
    """Drop None values: a missing key is nil in Lua anyway, and it keeps the file small."""
    return {k: v for k, v in d.items() if v is not None}


# ── my auctions ────────────────────────────────────────────────────────────
def mine_id(a: dict) -> str:
    """Stable id of one of your auctions: the AH's auction id, per character (older rows: item and time)."""
    if a.get("auction_id"):
        return f"a:{a['character_id']}:{a['auction_id']}"
    return f"a:{a['character_id']}:{a.get('market_id') or a['house']}:{a['item_id']}:{a['seen_at']}"


def _mine_row(ctx, a: dict) -> dict:
    dr = a.get("deposit_risk") or {}
    # h: the house kind (a neutral row without a market id is still the neutral house); g: the character's
    # GUID, so the game matches its own rows whatever the stored name looks like (realm or title suffix)
    kind = _kind_of(ctx, a.get("market_id")) or ("neutral" if a.get("house") == "neutral" else None)
    row = {"id": mine_id(a), "item": int(a["item_id"]), "n": a.get("name") or "", "ch": a.get("character"),
           "g": a.get("character_guid"), "aid": a.get("auction_id"), "h": kind, "q": a["quantity"],
           "u": a.get("unit"), "b": a.get("buyout"), "st": "s" if a["status"] == "sold" else "a",
           "tl": a.get("time_left_h"), "seen": _s(a.get("seen_at")), "cn": a.get("cheapest"),
           "uc": 1 if a.get("undercut") else None, "ub": a.get("undercut_by"), "ua": a.get("units_ahead"),
           "mv": a.get("market_value"), "net": a.get("net"), "ce": a.get("cost_each"),
           "ep": a.get("expected_profit"), "dc": dr.get("cost") if dr.get("known") else None,
           "ds": a.get("days_to_sell")}
    # active rows carry the sell quote's trust (P3-03); a sold row's amount is actual: no badge
    if a["status"] != "sold" and a.get("conf") is not None:
        row.update(ctx.trust(a))
    return _clean(row)


def _mine(ctx) -> tuple[dict, dict]:
    d = ctx.svc.my_auctions()
    rank = {True: 0, False: 1}
    # the dashboard's default order: undercut first, then active, then sold; newest seen first within.
    # Auctions past their time left have ended (GB-170): not sent as active
    rows = sorted([a for a in d["auctions"] if a["status"] != "ended"], key=lambda a: (2 if a["status"] == "sold" else rank[bool(a.get("undercut"))],
                                                -(a.get("seen_at") or 0)))
    out = ctx.cap([_mine_row(ctx, a) for a in rows], LIMIT_MINE)
    summary = _clean({"active": d["active"], "undercut": d["undercut"], "lv": d["listed_value"],
                      "sw": d["sold_waiting"], "ep": d["expected_profit"], "dc": d["deposit_cost"],
                      "os": _s(d.get("oldest_seen"))})
    return out, summary


# ── sales and the auction mail ─────────────────────────────────────────────
def sale_id(r: dict) -> str:
    return f"s:{r['item_id']}" if r.get("item_id") is not None else f"s:n:{r.get('name') or ''}"


def _sales(ctx) -> tuple[dict, dict, dict]:
    d = ctx.svc.sales(SALES_DAYS)
    rows = [_clean({"id": sale_id(r), "item": int(r["item_id"]) if r.get("item_id") is not None else None,
                    "n": r.get("name") or "", "sold": r.get("sold") or 0, "gross": r.get("gross") or 0,
                    "net": r.get("net") or 0, "sales": r.get("sales") or 0, "exp": r.get("expired") or 0,
                    "cxl": r.get("cancelled") or 0, "bought": r.get("bought") or 0, "paid": r.get("paid") or 0,
                    "avg": r.get("avg_unit"), "st": r.get("sell_through"), "last": _s(r.get("last_sale"))})
            for r in d["items"]]
    t = d["totals"]
    tot = _clean({"sold": t["sold"], "gross": t["gross"], "net": t["net"], "sales": t["sales"], "exp": t["expired"],
                  "bought": t["bought"], "paid": t["paid"], "st": t.get("sell_through"), "days": d["days"]})
    hist = [_clean({"id": f"m:{m['mail_id']}", "item": int(m["item_id"]) if m.get("item_id") is not None else None,
                    "n": m.get("item_name") or "", "k": m["kind"], "q": m["quantity"], "g": m.get("gross"),
                    "net": m.get("net"), "cut": m.get("cut"), "at": _s(m["occurred_at"]), "ch": m.get("character"),
                    "h": _kind_of(ctx, m.get("market_id"))})
            for m in d["recent"]]
    return ctx.cap(rows, LIMIT_SALES), tot, ctx.cap(hist, LIMIT_HIST)


# ── flip and craft trackers: realised next to projected ────────────────────
def track_id(kind: str, item_id) -> str:
    return f"{kind[0]}:{item_id}"


def _track(ctx) -> tuple[dict, dict]:
    from ...crafting.tracker import track as craft_track
    from ...flipping.tracker import track as flip_track
    rows: list[dict] = []
    summary: dict = {}
    for kind, fn in (("flip", flip_track), ("craft", craft_track)):
        try:
            d = fn(ctx.svc, TRACK_DAYS)
        except Exception as e:  # noqa: BLE001 - no mail / crafts yet must not cost the other tracker
            log.warning("in-game %s tracker: %r", kind, e)
            continue
        done = d["flips"] if kind == "flip" else d["sales"]
        real: dict = {}
        for f in done:
            r = real.setdefault(f["item_id"], {"units": 0, "profit": 0, "known": True, "name": f.get("name")})
            r["units"] += f["qty"]
            if f.get("profit") is None:
                r["known"] = False
            else:
                r["profit"] += f["profit"]
        by_open = {p["item_id"]: p for p in d["open"]}
        for iid in list(by_open) + [i for i in real if i not in by_open]:
            p, r = by_open.get(iid), real.get(iid)
            sell = (p or {}).get("sell") or {}
            rows.append(_clean({
                "id": track_id(kind, iid), "item": int(iid), "n": (p or {}).get("name") or (r or {}).get("name") or "",
                "k": kind, "q": p["qty"] if p else 0, "c": p.get("avg_cost") if p else None,
                "cost": (p.get("cost") if kind == "flip" else
                         (p["avg_cost"] * p["qty"] if p.get("avg_cost") is not None else None)) if p else None,
                "nu": sell.get("net_unit"), "sh": _kind_of(ctx, sell.get("market_id")), "ep": p.get("expected_profit") if p else None,
                "dh": p.get("days_held") if p and kind == "flip" else None, "oa": p.get("on_ah") if p else None,
                "rp": r["profit"] if r and r["known"] else None, "ru": r["units"] if r else None,
                "rc": p.get("recipe") if p and kind == "craft" else None}))
        if kind == "flip":
            a = d["all"]
            summary["flip"] = _clean({"n": a["flips"], "units": a["units"], "cost": a["cost"], "profit": a["profit"],
                                      "roi": a["roi"], "wins": a["wins"], "oc": d["open_cost"], "oe": d["open_expected"]})
        else:
            s = d["summary"]
            summary["craft"] = _clean({"n": s["sales"], "units": s["sold_units"], "rev": s["revenue"], "profit": s["profit"],
                                       "roi": s["roi"], "wins": s["wins"], "oc": round(d["open_cost"]), "oe": d["open_expected"]})
    # the biggest money first, either way: realised or projected
    rows.sort(key=lambda r: -max(abs(r.get("rp") or 0), abs(r.get("ep") or 0)))
    summary["days"] = TRACK_DAYS
    return ctx.cap(rows, LIMIT_TRACK), summary


# ── Disenchant Tracker: per item, realised next to projected ───────────────
def de_id(item_key) -> str:
    return f"d:{item_key or 'unknown'}"


def _disenchant(ctx) -> tuple[dict, dict] | None:
    from ...disenchanting.tracker import track as de_track
    try:
        d = de_track(ctx.svc, TRACK_DAYS)
    except Exception as e:  # noqa: BLE001 - no disenchant data must not cost the other views
        log.warning("in-game disenchant tracker: %r", e)
        return None
    quote = {m["item_id"]: m for m in d["materials"]}
    rows = []
    for i in d["items"]:
        mats = i["mats"]
        # the trust of the weakest quote among its materials (the projected value leans on all of them)
        qs = [quote[m["item_id"]] for m in mats if m["item_id"] in quote]
        weak = min(qs, key=lambda q: q.get("conf") or 0) if qs else None
        row = {"id": de_id(i["item_key"]), "item": i["item_id"],
               "n": i["name"] or (None if i["item_id"] else "(item not known)"), "cnt": i["count"],
               "c": i["cost"] if i["cost_known"] else None, "cu": i["cost_unknown"] or None,
               "ce": i["cost_estimated"] or None, "rv": i["realised"], "pv": i["projected"],
               "rp": i["realised_profit"], "pp": i["projected_profit"],
               "m": [[m["item_id"], m["qty"]] for m in mats[:4]] or None}
        if weak is not None and i["projected"]:
            row.update(ctx.trust(weak))
        rows.append(_clean(row))
    rows.sort(key=lambda r: (-(r.get("cnt") or 0), -abs(r.get("pp") or 0)))
    s = d["summary"]
    priced = [b for b in d["bands"] if b.get("expected_per")]
    exp = sum(b["expected_per"] * b["n"] for b in priced)
    summary = _clean({"n": s["count"], "cost": s["cost"], "rv": s["realised"], "pv": s["projected"],
                      "rp": s["realised_profit"], "pp": s["projected_profit"], "rr": s["realised_roi"],
                      "pr": s["projected_roi"], "uk": s["item_unknown"] or None, "cu": s["cost_unknown"] or None,
                      "luck": round(sum(b["value_per"] * b["n"] for b in priced) / exp, 3) if exp else None,
                      "days": d["days"]})
    return ctx.cap(rows, LIMIT_DE), summary


# ── watchlist (the /api/watchlist handler's rows) ──────────────────────────
def watch_id(market_id: str, item_key: str) -> str:
    return f"w:{market_id}:{item_key}"


def watch_rows(svc, now: int) -> list[dict]:
    """The rows GET /api/watchlist returns (api/server.py App.watchlist): value now and its age."""
    out = []
    for w in svc.repo.query("SELECT * FROM watchlist ORDER BY created_at DESC"):
        pv = svc.h.live_price(w["market_id"], w["item_key"], now)
        out.append({**w, "value": pv.value, "live": pv.is_live, "observed_at": pv.observed_at,
                    "name": svc.names([w["item_key"]]).get(w["item_key"]), "_pv": pv})
    return out


def _watch(ctx) -> dict:
    rows = []
    for w in watch_rows(ctx.svc, ctx.now):
        pv = w.pop("_pv")
        key = w["item_key"]
        trust = None
        if pv.observed_at is not None:
            basis = "live" if pv.is_live else ("last_seen" if pv.last_value is not None else "none")
            trust = ctx.trust({"conf": pv.confidence.score if pv.confidence else None,
                               "age": max(0, (ctx.now - pv.observed_at) // 1000), "basis": basis,
                               "flags": ["stale"] if pv.stale else (["thin"] if pv.stats and pv.stats.thin else [])})
        rows.append(_clean({"id": watch_id(w["market_id"], key), "item": int(key) if key.isdigit() else None,
                            "n": w.get("name") or "", "m": w["market_id"], "k": key, "h": _kind_of(ctx, w["market_id"]),
                            "v": w["value"], "lv": 1 if w["live"] else 0, "last": pv.last_value if not w["live"] else None,
                            "ob": _s(w["observed_at"]), **(trust or {})}))
    return ctx.cap(rows, LIMIT_WATCH)


def build(ctx):
    if not ctx.houses:
        return None                    # no house in the file yet (as the other tabs): no section
    mine, summary = _mine(ctx)
    sales, tot, hist = _sales(ctx)
    track, tsum = _track(ctx)
    done = done_for_file(ctx.svc.repo.get_setting(DONE_KEY) or [])
    last = ctx.svc.repo.get_setting(DONE_KEY + ".last") or None
    out = {"mine": mine, "sum": summary, "sales": sales, "stot": tot, "hist": hist, "track": track, "tsum": tsum,
           "watch": _watch(ctx), "done": done}
    de = _disenchant(ctx)
    if de is not None:
        out["de"], out["dsum"] = de
    if last:
        out["last"] = last
    return out


def _acct(e) -> str:
    return str(e[2]) if isinstance(e, (list, tuple)) and len(e) > 2 and e[2] else ""


def done_for_file(done: list) -> list:
    """The applied request keys the game is told about: each WoW account's newest DONE_EXPORT (GB-075:
    one list for all accounts exported only the newest 100, so another account's stayed queued and
    were applied again once they fell out of the list)."""
    by: dict[str, list] = {}
    for e in done:
        if isinstance(e, (list, tuple)) and e:
            by.setdefault(_acct(e), []).append(str(e[0]))
    out: list = []
    for keys in by.values():
        out.extend(keys[-DONE_EXPORT:])
    return out[-DONE_EXPORT_MAX:]


def _trim_done(done: list) -> list:
    """The newest DONE_KEEP per account, in the order they were applied."""
    count: dict[str, int] = {}
    keep = []
    for e in reversed(done):
        a = _acct(e)
        count[a] = count.get(a, 0) + 1
        if count[a] <= DONE_KEEP:
            keep.append(e)
    return keep[::-1]


# ── requests from the game (GoldIntelDB.tabReq), applied by the importer ───
OPS = ("watch", "unwatch", "remove")


def apply_requests(repo, reqs, now: int, warnings: list | None = None, account: str = "") -> dict:
    """Apply the tab's queued requests once each. reqs: the SavedVariables list of
    {k, op = "watch"|"unwatch"|"remove", m = market id, id = item, tr = "flip"|"craft", q, why, t}.
    A request that doesn't validate is skipped and named in `warnings` (never raises: the import goes on).
    Returns {"applied": n, "skipped": n}."""
    from ...flipping.tracker import REASONS
    from ..svparser import as_list
    try:
        reqs = as_list(reqs)
    except TypeError:
        if warnings is not None:
            warnings.append("in-game requests: not a list (ignored)")
        return {"applied": 0, "skipped": 0}
    done = repo.get_setting(DONE_KEY) or []
    seen = {e[0] for e in done if isinstance(e, (list, tuple)) and e}
    applied = skipped = 0
    for r in reqs[:MAX_REQUESTS]:
        k = str(r.get("k") or "")[:40] if isinstance(r, dict) else ""
        if not k or k in seen:
            continue
        op = r.get("op")
        why = None
        try:
            iid = int(r.get("id"))
            if iid <= 0 or op not in OPS:
                raise ValueError("bad op or item")
            t = int(r.get("t") or 0)
            at = t * 1000 if 0 < t * 1000 <= now + 86_400_000 else now
            if op in ("watch", "unwatch"):
                m = str(r.get("m") or "")
                if repo.get_market(m) is None:
                    raise ValueError(f"unknown market {m!r}")
                if op == "watch":
                    repo.conn.execute("INSERT OR IGNORE INTO watchlist (market_id, item_key, created_at) VALUES (?,?,?)",
                                      (m, str(iid), at))
                else:
                    repo.conn.execute("DELETE FROM watchlist WHERE market_id=? AND item_key=?", (m, str(iid)))
            else:
                tr, q, why = r.get("tr"), int(r.get("q")), r.get("why")
                if tr not in ("flip", "craft") or why not in REASONS or not 0 < q <= 100_000:
                    raise ValueError("bad tracker, reason or quantity")
                repo.conn.execute("INSERT INTO tracker_removal (tracker, item_id, quantity, reason, value, note, created_at) "
                                  "VALUES (?,?,?,?,?,?,?)", (tr, iid, q, why, None, "in game", at))
        except (TypeError, ValueError) as e:
            skipped += 1
            if warnings is not None:
                warnings.append(f"in-game request {k} ({op}) skipped: {e}")
            # a bad request is answered too, so the game stops sending it (the warning names it)
        else:
            applied += 1
        done.append([k, now, str(account or "")[:40]])
        seen.add(k)
    if applied or skipped:
        repo.set_setting(DONE_KEY, _trim_done(done))
        repo.set_setting(DONE_KEY + ".last", {"t": now // 1000, "ok": applied, "bad": skipped})
    return {"applied": applied, "skipped": skipped}
