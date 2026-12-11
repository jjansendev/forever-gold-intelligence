"""Event playbooks: what past raid releases put in demand, applied to the events on the Events page.

The playbook file (data/event_playbook.json, versioned, every claim with sources) lists per raid
archetype ("any new level-60 raid", "fire raid", ...) the consumables that saw more demand at past
releases (Classic 2019-2020, Season of Discovery, the Anniversary realms, Forever's own pre-raid
weeks), why (the mechanic), how sure, and the Forever recipe that makes each one, so its materials
are flagged too. Nothing in it is a price forecast: where no source gives a figure, it says so.

For an event this module adds YOUR numbers to that list, per item at the house you look at: the
current price, the 30-day median, what is listed, what you hold (bags, bank, your auctions, characters
that trade here), the craft cost against the sell price after the AH cut, and suggested actions by
fixed rules (stock up materials / craft before launch / sell into the spike). Every action is an
estimate, not a guarantee, and says what it rests on.

After an event starts, "what actually happened" is measured from this app's own history: the median
daily market value, units listed and estimated sales in the WINDOW days from the event against the
WINDOW days before. Those results are kept (setting `events.measured`, written by the daily
maintenance before the sales estimates are pruned at 30 days) and shown next to the historical
evidence for the same item at later events: the playbook learns from your houses.
"""
from __future__ import annotations

import json
import threading
from statistics import median

from .money import format_copper

DAY_MS = 86_400_000
WINDOW = 7                      # days before/after an event that are compared
MEASURED_KEY = "events.measured"
PLAYBOOKS_KEY = "events.playbooks"     # {event_id: [playbook keys]} for events you added
STORE_VERSION = 1
FLAG_HORIZON = 30               # days ahead an event flags its items in Deals, Crafting and the briefing

# Action rules: thresholds on today's price against the usual (30-day median) price.
CHEAP = 1.05                    # at or below usual (+5%): "stock up"
DEAR = 1.25                     # 25%+ above usual: "already up, don't chase"
SPIKE = 1.15                    # after launch, 15%+ above usual: "sell into the spike"
ESTIMATE = "estimate, not a guarantee"

_LOCK = threading.Lock()
_DOC: dict | None = None


def load() -> dict:
    """The bundled playbook file (read once per process)."""
    global _DOC
    with _LOCK:
        if _DOC is None:
            from importlib import resources
            _DOC = json.loads(resources.files("goldintel").joinpath("data/event_playbook.json").read_text(encoding="utf-8"))
        return _DOC


def validate(doc: dict, item_names: dict[int, str] | None = None) -> list[str]:
    """Problems with a playbook file: unknown sources or history ids, items missing from the catalogue
    (`item_names`: id -> name of the client catalogue) or named differently, recipes without reagents."""
    errs: list[str] = []
    if doc.get("format") != 1:
        errs.append(f"format {doc.get('format')!r} is not 1")
    if not doc.get("version"):
        errs.append("no version")
    src, hist = doc.get("sources") or {}, doc.get("history") or {}
    for k, s in src.items():
        if not str(s.get("url", "")).startswith("https://"):
            errs.append(f"source {k}: no https url")
    for k, h in hist.items():
        if not h.get("sources"):
            errs.append(f"history {k}: no sources")
        errs += [f"history {k}: unknown source {s}" for s in h.get("sources") or [] if s not in src]
        if "magnitude" not in h:
            errs.append(f"history {k}: magnitude must be given (null when no source quantifies it)")
    for pk, p in (doc.get("playbooks") or {}).items():
        errs += [f"playbook {pk}: unknown history {e}" for e in p.get("evidence") or [] if e not in hist]
        for it in (p.get("items") or []) + (p.get("materials") or []):
            iid, nm = it.get("item_id"), it.get("name")
            errs += [f"{pk}/{nm}: unknown history {e}" for e in it.get("evidence") or [] if e not in hist]
            if not it.get("why"):
                errs.append(f"{pk}/{nm}: no reason")
            if it.get("role") == "consumable" and it.get("confidence") not in ("high", "medium", "low"):
                errs.append(f"{pk}/{nm}: confidence must be high, medium or low")
            if item_names is not None:
                if iid not in item_names:
                    errs.append(f"{pk}/{nm}: item {iid} is not in the catalogue")
                elif item_names[iid] != nm:
                    errs.append(f"{pk}/{nm}: item {iid} is {item_names[iid]!r} in the catalogue")
            rc = it.get("recipe")
            if rc is not None:
                if not rc.get("reagents") or not (rc.get("makes") or 0) > 0:
                    errs.append(f"{pk}/{nm}: recipe without reagents or output")
                if item_names is not None:
                    errs += [f"{pk}/{nm}: reagent {a} not in the catalogue" for a, _q in rc.get("reagents") or []
                             if a not in item_names]
    for ek, e in (doc.get("events") or {}).items():
        errs += [f"event {ek}: unknown playbook {k}" for k in e.get("playbooks") or [] if k not in (doc.get("playbooks") or {})]
        errs += [f"event {ek}: unknown source {s}" for s in (e.get("sources") or []) + (e.get("note_sources") or []) if s not in src]
    for s in doc.get("schedule") or []:
        if not s.get("sources"):
            errs.append(f"schedule {s.get('name')}: no sources")
        errs += [f"schedule {s.get('name')}: unknown source {x}" for x in s.get("sources") or [] if x not in src]
    return errs


# ── which playbooks an event uses ────────────────────────────────────────────
def playbooks_for(repo, ev: dict, doc: dict | None = None) -> list[str]:
    doc = doc or load()
    if ev.get("recurs"):
        return []
    known = doc["playbooks"]
    if ev.get("key") and ev["key"] in doc["events"]:
        return list(doc["events"][ev["key"]]["playbooks"])
    mine = (repo.get_setting(PLAYBOOKS_KEY) or {}).get(str(ev.get("event_id")))
    if mine:
        return [k for k in mine if k in known]
    # an event you added with raid consumables: the general raid playbook (you can add a resistance one)
    return ["raid_general"] if "raid_consumables" in (ev.get("categories") or "") else []


def items_for(keys: list[str], doc: dict | None = None, vendor: set[int] | None = None) -> list[dict]:
    """The playbooks' consumables, then their materials (listed ones and the recipes' reagents that no
    vendor sells), each once: `playbooks` (which ones list it) and, for materials, `used_in`."""
    doc = doc or load()
    vendor = set(vendor or ()) | set(doc.get("vendor_materials") or [])
    out: dict[int, dict] = {}
    for k in keys:
        for it in doc["playbooks"][k]["items"]:
            row = out.setdefault(it["item_id"], {**it, "playbooks": [], "evidence": list(it.get("evidence") or [])})
            row["playbooks"].append(k)
    mats: dict[int, dict] = {}
    for k in keys:
        for it in doc["playbooks"][k].get("materials") or []:
            if it["item_id"] in out:
                continue
            row = mats.setdefault(it["item_id"], {**it, "playbooks": [], "used_in": [], "evidence": list(it.get("evidence") or [])})
            if k not in row["playbooks"]:
                row["playbooks"].append(k)
    for c in list(out.values()):
        for a, q in (c.get("recipe") or {}).get("reagents") or []:
            if a in vendor or a in out:
                continue
            row = mats.setdefault(a, {"item_id": a, "name": None, "role": "material", "why": None, "evidence": [],
                                      "playbooks": [], "used_in": []})
            row["used_in"].append({"item_id": c["item_id"], "name": c["name"], "qty": q})
            for k in c["playbooks"]:
                if k not in row["playbooks"]:
                    row["playbooks"].append(k)
    for m in mats.values():
        if not m.get("why"):
            m["why"] = "Material for " + ", ".join(f"{u['name']} (x{u['qty']:g})" for u in m["used_in"]) + "."
    return list(out.values()) + list(mats.values())


# ── measured results ─────────────────────────────────────────────────────────
def measure(repo, market_id: str, item_key: str, day: int, today: int, window: int = WINDOW) -> dict | None:
    """What happened around `day` at this house, from our own history: medians of the daily market
    value, units listed and estimated sales (all sources of a day added up) in the `window` days from
    the event vs the `window` days before. Multipliers are after/before. None: under 3 days of prices
    before or none after."""
    lo, hi = day - window, min(today, day + window - 1)
    rows = repo.query("SELECT day, market_value, units_listed FROM price_daily WHERE market_id=? AND item_key=? "
                      "AND day BETWEEN ? AND ? AND market_value IS NOT NULL", (market_id, item_key, lo, hi))
    pb = [r["market_value"] for r in rows if r["day"] < day]
    pa = [r["market_value"] for r in rows if r["day"] >= day]
    if len(pb) < 3 or not pa:
        return None
    ub = [r["units_listed"] for r in rows if r["day"] < day]
    ua = [r["units_listed"] for r in rows if r["day"] >= day]
    sales = {r["day"]: r["s"] for r in repo.query(
        "SELECT day, SUM(sales_est) s FROM demand2_daily WHERE market_id=? AND item_key=? AND day BETWEEN ? AND ? "
        "GROUP BY day", (market_id, item_key, lo, hi))}
    sb = [v for d, v in sales.items() if d < day]
    sa = [v for d, v in sales.items() if d >= day]
    b, a = median(pb), median(pa)

    def ratio(x, y):
        return round(y / x, 4) if x else None
    out = {"before": round(b), "after": round(a), "price_x": ratio(b, a), "change": round(a / b - 1, 4),
           "units_before": round(median(ub)), "units_after": round(median(ua)), "supply_x": ratio(median(ub), median(ua)),
           "days_before": len(pb), "days_after": len(pa), "window": window}
    if len(sb) >= 3 and sa:
        out.update(sales_before=round(median(sb), 2), sales_after=round(median(sa), 2),
                   sales_x=ratio(median(sb), median(sa)))
    return out


def _event_store_key(ev: dict) -> str:
    return ev.get("key") or f"user:{ev['event_id']}"


def record(repo, now: int, window: int = WINDOW, max_age_days: int = 30) -> int:
    """Keep the measured results of events that started in the last `max_age_days` days, per house and
    playbook item (run by the daily maintenance before demand2_daily is pruned; a result is updated
    until its window is complete, then kept as it is). Returns the number of item results written."""
    today = now // DAY_MS
    doc = load()
    store = repo.get_setting(MEASURED_KEY) or {"v": STORE_VERSION, "events": {}}
    n = 0
    vendor = set(repo.vendor_buy_prices())
    for e in repo.query("SELECT * FROM content_event WHERE recurs IS NULL AND day<=? AND day>=?",
                        (today - 1, today - max_age_days)):
        ev = dict(e)
        keys = playbooks_for(repo, ev, doc)
        if not keys:
            continue
        ids = [str(i["item_id"]) for i in items_for(keys, doc, vendor)]
        rec = store["events"].setdefault(_event_store_key(ev), {"name": ev["name"], "day": ev["day"], "markets": {}})
        rec.update(name=ev["name"], day=ev["day"], playbooks=keys)
        mkts = [r["market_id"] for r in repo.query(
            f"SELECT DISTINCT market_id FROM price_daily WHERE day BETWEEN ? AND ? AND item_key IN ({','.join('?' * len(ids))})",
            (ev["day"] - window, ev["day"] + window - 1, *ids))]
        for m in mkts:
            have = rec["markets"].setdefault(m, {})
            for k in ids:
                old = have.get(k)
                if old and old.get("days_after", 0) >= window:
                    continue                      # complete: kept as measured
                res = measure(repo, m, k, ev["day"], today, window)
                if res:
                    have[k] = {**res, "measured_at": now}
                    n += 1
    if n:
        repo.set_setting(MEASURED_KEY, store)
    return n


def learned(repo, market_id: str, item_ids: list[int], today: int, exclude_event: int | None = None) -> dict[int, list[dict]]:
    """item -> what was measured at earlier events: live from our history when it still has the data,
    else the kept result. At this house first; other houses are listed too (marked)."""
    store = (repo.get_setting(MEASURED_KEY) or {}).get("events") or {}
    out: dict[int, list[dict]] = {}
    evs = [dict(e) for e in repo.query("SELECT * FROM content_event WHERE recurs IS NULL AND day<=?", (today - 1,))]
    for ev in evs:
        if ev["event_id"] == exclude_event:
            continue
        kept = (store.get(_event_store_key(ev)) or {}).get("markets") or {}
        for iid in item_ids:
            k = str(iid)
            live = measure(repo, market_id, k, ev["day"], today)
            res, how = (live, "measured from this app's history") if live else ((kept.get(market_id) or {}).get(k), "kept result")
            if res:
                out.setdefault(iid, []).append({"event": ev["name"], "day": ev["day"], "market_id": market_id,
                                                "this_house": True, "basis": how, **res})
            for m, items in kept.items():
                if m != market_id and items.get(k):
                    out.setdefault(iid, []).append({"event": ev["name"], "day": ev["day"], "market_id": m,
                                                    "this_house": False, "basis": "kept result", **items[k]})
    return out


# ── holdings ─────────────────────────────────────────────────────────────────
def holdings(svc, market_id: str, item_ids: list[int]) -> dict[int, dict]:
    """item -> {bags, bank, auctions, total} over the newest snapshot of each place of the characters
    that trade at this house."""
    if not item_ids:
        return {}
    here = svc.characters_at(market_id)
    out: dict[int, dict] = {}
    q = ",".join("?" * len(item_ids))
    for r in svc.repo.query(
            f"""SELECT s.item_id, s.character_id cid, s.location loc, SUM(s.quantity) q FROM inventory_snapshot s
                JOIN (SELECT character_id, location, MAX(observed_at) t FROM inventory_snapshot
                      WHERE location IN ('bags','bank','auctions') GROUP BY character_id, location) m
                  ON m.character_id=s.character_id AND m.location=s.location AND m.t=s.observed_at
                WHERE s.item_id IN ({q}) GROUP BY s.item_id, s.character_id, s.location""", list(item_ids)):
        if r["cid"] not in here:
            continue
        h = out.setdefault(r["item_id"], {"bags": 0, "bank": 0, "auctions": 0, "total": 0})
        h[r["loc"]] += r["q"]
        h["total"] += r["q"]
    return out


# ── the view ─────────────────────────────────────────────────────────────────
def _phase(days_until: int, doc: dict) -> str:
    t = doc["timing"]
    if days_until > t["stock_window_days"]:
        return "early"
    if days_until > 0:
        return "stock"
    if -days_until < t["sell_window_days"]:
        return "launch"
    return "after"


def _no_price(row: dict) -> str:
    if not row.get("market_value") and not row.get("median_30d"):
        return "No price at this house yet"
    if not row.get("market_value"):
        return "Not seen in a recent scan of this house (no current price)"
    return "Under a few days of prices here (no usual price yet)"


def actions(row: dict, phase: str, cut: float) -> list[dict]:
    """Suggested actions for one row by fixed rules (module constants). Each is an estimate."""
    now, usual = row.get("market_value"), row.get("median_30d")
    held = (row.get("held") or {}).get("total") or 0
    rel = (now / usual) if now and usual else None
    out: list[dict] = []

    def add(code, text):
        out.append({"code": code, "text": text})
    if phase in ("early", "stock"):
        if row["role"] == "material":
            if rel is None:
                add("no_price", _no_price(row) + ": can't say if it's cheap.")
            elif rel <= CHEAP:
                add("stock_mats", f"Stock up now: {rel - 1:+.0%} vs its usual price" + (" (the stock-up window is open)" if phase == "stock" else ""))
            elif rel >= DEAR:
                add("wait", f"Already {rel - 1:+.0%} vs usual: buying now pays the spike in advance")
            else:
                add("watch", f"{rel - 1:+.0%} vs usual: buy gradually, on dips")
        else:
            c = row.get("craft") or {}
            pays = c.get("margin") is not None and c["margin"] > 0
            if pays:
                add("craft", f"Craft before launch: materials {format_copper(c['cost'])} vs {format_copper(c['net'])} after the {cut:.0%} cut")
            if rel is None:
                add("no_price", _no_price(row) + ".")
            elif rel >= DEAR:
                add("wait", f"Already {rel - 1:+.0%} vs usual")
            elif not pays and rel <= CHEAP:
                cheaper = c.get("cost") is not None and now is not None and now < c["cost"]
                add("stock", f"Buy finished now: {rel - 1:+.0%} vs its usual price" + (" (cheaper than crafting it)" if cheaper else ""))
            elif not pays:
                add("watch", f"{rel - 1:+.0%} vs usual" + ("; crafting doesn't pay at today's prices" if c.get("margin") is not None else ""))
        if held and row["role"] == "consumable":
            add("hold", f"Hold your {held} for launch week")
    elif phase == "launch":
        if held and rel is not None and rel >= SPIKE:
            add("sell", f"Sell into the spike: {rel - 1:+.0%} vs usual (you hold {held})")
        elif held:
            add("hold_or_sell", "Not above its usual price yet" + (f" ({rel - 1:+.0%})" if rel is not None else ""))
        c = row.get("craft") or {}
        if row["role"] == "consumable" and c.get("margin") is not None and c["margin"] > 0:
            add("craft", f"Crafting still pays: materials {format_copper(c['cost'])} vs {format_copper(c['net'])} after the cut")
    else:
        add("measured", "The launch window has passed: see what was measured")
    if row.get("provisional") and rel is not None:
        add("thin", f"The usual price rests on only {row.get('days_of_history')} day(s) of history here")
    return out


def view(svc, market_id: str, event_id: int) -> dict:
    """The Events page's playbook for one event at one house."""
    from .fees import cut_rate
    from .market.analysis import analyse_item
    repo = svc.repo
    doc = load()
    ev = repo.one("SELECT * FROM content_event WHERE event_id=?", (event_id,))
    if ev is None:
        raise KeyError("no such event")
    ev = dict(ev)
    now = svc.clock()
    today = now // DAY_MS
    keys = playbooks_for(repo, ev, doc)
    days_until = ev["day"] - today
    phase = _phase(days_until, doc) if keys else None
    cut = cut_rate(svc.house_type(market_id))
    base = {"event": ev, "days_until": days_until, "started": days_until <= 0, "phase": phase, "playbooks": [],
            "playbook_version": doc["version"], "timing": doc["timing"], "items": [], "cut_rate": cut,
            "label": ESTIMATE, "sources": doc["sources"], "history": doc["history"],
            "event_info": doc["events"].get(ev.get("key") or "", None),
            "not_in_forever": doc.get("not_in_forever") or []}
    if ev.get("recurs") or not keys:
        base["why_empty"] = ("a recurring event: its pattern is measured on the plan below" if ev.get("recurs")
                             else "no playbook for this event (an event you added without raid consumables)")
        return base
    base["playbooks"] = [{"key": k, **{f: doc["playbooks"][k][f] for f in ("label", "mechanic", "evidence")}} for k in keys]
    rows = items_for(keys, doc, set(repo.vendor_buy_prices()))
    ids = [r["item_id"] for r in rows]
    names = svc.names([str(i) for i in ids])
    held = holdings(svc, market_id, ids)
    reag, sell = svc._providers(market_id, "current")
    known = repo.known_recipe_ids()
    past = learned(repo, market_id, ids, today, exclude_event=event_id)
    started = days_until <= 0
    for r in rows:
        iid = r["item_id"]
        a = analyse_item(repo, svc.h, market_id, str(iid), now, names.get(str(iid)) or r.get("name"))
        r["name"] = r.get("name") or a.name or names.get(str(iid))
        r.update(market_value=a.market_value if a.live else None, median_30d=a.hist_median_30d,
                 units_listed=a.units if a.live else None, demand_per_day=a.demand.get("units_per_day"),
                 days_of_history=a.days_of_history, data_as_of=a.observed_at, held=held.get(iid),
                 provisional=a.days_of_history < 7)
        from .market.demand import external_keys
        r.update(external_keys(a.demand))      # TSM's figures shaped the stock rate: the marker (no key otherwise)
        if r["market_value"] and r["median_30d"]:
            r["now_vs_usual"] = round(r["market_value"] / r["median_30d"] - 1, 4)
        dpd = r.get("demand_per_day")
        if dpd and r.get("units_listed") is not None and dpd > 0:
            r["supply_days"] = round(r["units_listed"] / dpd, 1)
        rc = r.get("recipe")
        if rc:
            cost, missing = 0.0, []
            for m, q in rc["reagents"]:
                p = reag.price(m)
                if p is None:
                    missing.append(m)
                else:
                    cost += p.value * q
            sp = sell.price(iid)
            c: dict = {"recipe_id": rc["recipe_id"], "profession": rc["profession"], "known": rc["recipe_id"] in known,
                       "missing": missing}
            if not missing:
                c["cost"] = round(cost / rc["makes"])
            if sp is not None:
                c["sell"] = round(sp.value)
                c["net"] = round(sp.value * (1 - cut))
                c["sell_basis"] = sp.method
            if "cost" in c and "net" in c:
                c["margin"] = c["net"] - c["cost"]
            r["craft"] = c
        if started:
            res = measure(repo, market_id, str(iid), ev["day"], today)
            if res:
                r["measured"] = res
        if past.get(iid):
            r["learned"] = past[iid]
        r["actions"] = actions(r, phase or "early", cut)
        r["estimate"] = True
    measured = [r["measured"] for r in rows if r.get("measured")]
    base["items"] = rows
    base["summary"] = {
        "consumables": sum(1 for r in rows if r["role"] == "consumable"),
        "materials": sum(1 for r in rows if r["role"] == "material"),
        "held_items": sum(1 for r in rows if (r.get("held") or {}).get("total")),
        "measured_items": len(measured),
        "median_price_x": round(median(m["price_x"] for m in measured), 4) if measured else None,
    }
    base["rules"] = [f"stock up: today's price at most {CHEAP - 1:.0%} over its 30-day median",
                     f"already up: {DEAR - 1:.0%}+ over it", f"sell into the spike: {SPIKE - 1:.0%}+ over it after launch",
                     f"craft: materials (cheapest of vendor and AH now) under the sell price after the {cut:.0%} AH cut",
                     f"measured: medians of the {WINDOW} days from the event vs the {WINDOW} days before (this app's history)"]
    from .market.demand import add_credits
    return add_credits(base, rows)


# ── flags for other pages ────────────────────────────────────────────────────
def flags(repo, today: int, horizon: int = FLAG_HORIZON) -> dict[int, dict]:
    """item id -> the nearest upcoming (or just started) event whose playbook lists it:
    {event_id, event, days, role, confidence}. Small and cheap: no prices."""
    doc = load()
    out: dict[int, dict] = {}
    sell = doc["timing"]["sell_window_days"]
    vendor = set(doc.get("vendor_materials") or [])
    for e in repo.query("SELECT * FROM content_event WHERE recurs IS NULL AND day BETWEEN ? AND ? ORDER BY day",
                        (today - sell + 1, today + horizon)):
        ev = dict(e)
        keys = playbooks_for(repo, ev, doc)
        for it in items_for(keys, doc, vendor) if keys else []:
            out.setdefault(it["item_id"], {"event_id": ev["event_id"], "event": ev["name"], "days": ev["day"] - today,
                                           "role": it["role"], "confidence": it.get("confidence")})
    return out


def short_name(name: str, n: int = 40) -> str:
    s = str(name or "")
    return s if len(s) <= n else s[: n - 1] + "…"


def upcoming(repo, today: int, horizon: int = FLAG_HORIZON) -> dict | None:
    """The nearest non-recurring event with a playbook in the next `horizon` days (or under way)."""
    doc = load()
    sell = doc["timing"]["sell_window_days"]
    for e in repo.query("SELECT * FROM content_event WHERE recurs IS NULL AND day BETWEEN ? AND ? ORDER BY day",
                        (today - sell + 1, today + horizon)):
        ev = dict(e)
        keys = playbooks_for(repo, ev, doc)
        if keys:
            return {"event": ev, "days": ev["day"] - today, "playbooks": keys}
    return None


def stock_now(svc, market_id: str, up: dict, limit: int = 3) -> list[str]:
    """Names of up to `limit` playbook materials at or below their usual price at this house (the
    in-game line). Same rule as the 'stock_mats' action."""
    from .market.analysis import analyse_item
    repo = svc.repo
    now = svc.clock()
    rows = [r for r in items_for(up["playbooks"], None, set(repo.vendor_buy_prices())) if r["role"] == "material"]
    names = svc.names([str(r["item_id"]) for r in rows])
    out = []
    for r in rows:
        a = analyse_item(repo, svc.h, market_id, str(r["item_id"]), now, names.get(str(r["item_id"])))
        if a.live and a.market_value and a.hist_median_30d and a.market_value <= a.hist_median_30d * CHEAP:
            out.append(a.name or names.get(str(r["item_id"])) or str(r["item_id"]))
            if len(out) >= limit:
                break
    return out
