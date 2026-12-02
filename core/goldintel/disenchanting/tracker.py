"""Disenchant Tracker: what your disenchants cost, what they gave, and what that made.

Disenchants come from the addon (a successful Disenchant cast, the item it targeted when the client
said, and the materials the loot window or the loot messages gave; disenchanting/records.py).

Cost basis of the disenchanted item, in this order:
  1. a tracked craft or buy: the item came out of one of your crafts (Craft Tracker) or AH purchases
     (Flip Tracker). That unit is taken off the tracker automatically, reason "disenchanted", so it
     isn't counted twice (here and as an open position there), at the cost the tracker had for it;
  2. otherwise your last AH purchase of that item before the disenchant (auction mail);
  3. otherwise the item's 30-day median at your house at the time: an estimate, labelled so;
  4. otherwise unknown (left out of profit and ROI, never guessed).
A unit you had already taken off a tracker yourself as "disenchanted" covers the automatic one (no
double removal); its cost is the one that removal had.

Value of the materials:
  realised   sales of those materials (your auction mail), matched to your disenchanted units oldest
             first (a sale only takes units received before it): what the sale paid after the cut;
  projected  the units not sold yet at the house's sell quote now, after its cut (market/quote.py), with
             the quote's trust (confidence, age, flags). An estimate, never a guarantee.
Profit and ROI are given twice, never mixed: realised (the sales minus the cost share of what sold, by
value) and projected (the sales plus the unsold units at the quote, minus the whole cost).

Outcome rates ("luck"): each disenchant of a known item is put in its disenchant band
(market/disenchant.py: item class, quality, item level). Per band: the average units of each material
you got per disenchant and how often each came, next to the table's expected average. With at least
min_n complete disenchants in a band (setting de.min_n, default MIN_BAND_N), "your rates" are shown beside
"typical". my_rates(): the "My disenchant rates" panel (disenchanting/rates.py: the rates every value uses).
"""
from __future__ import annotations

import logging
from collections import defaultdict

from ..flipping.tracker import _proceeds
from .removals import coverage

log = logging.getLogger("goldintel.disenchanting")

DAY_MS = 86_400_000
WINDOWS = (30, 60, 90)
MIN_BAND_N = 20                 # disenchants per band before "your rates" are shown next to "typical"
LIMIT_EVENTS = 500

# Classic's materials by kind (market/disenchant.py's tables use the same ids)
DUST = {10940, 11083, 11137, 11176, 16204}
ESSENCE = {10938, 10939, 10998, 11082, 11134, 11135, 11174, 11175, 16202, 16203}
SHARD = {10978, 11084, 11138, 11139, 11177, 11178, 14343, 14344}
CRYSTAL = {20725}
KINDS = (("dust", DUST), ("essence", ESSENCE), ("shard", SHARD), ("crystal", CRYSTAL))

BASIS_LABEL = {"craft": "crafted (Craft Tracker material cost)", "flip": "bought (Flip Tracker)",
               "purchase": "your last AH purchase of it", "market": "market value then (estimated)",
               "unknown": "unknown"}


def mat_kind(item_id: int) -> str | None:
    for k, ids in KINDS:
        if item_id in ids:
            return k
    return None


# ── the tracker ────────────────────────────────────────────────────────────
def _events(repo, since: int) -> list[dict]:
    rows = repo.query("SELECT e.*, c.name char_name FROM de_event e LEFT JOIN character c USING (character_id) "
                      "WHERE e.occurred_at>=? ORDER BY e.occurred_at, e.de_id", (since,))
    mats: dict[int, dict[int, int]] = defaultdict(dict)
    if rows:
        for m in repo.query("SELECT m.de_id, m.item_id, m.quantity FROM de_mat m JOIN de_event e USING (de_id) "
                            "WHERE e.occurred_at>=?", (since,)):
            mats[m["de_id"]][m["item_id"]] = m["quantity"]
    for r in rows:
        r["mats"] = mats.get(r["de_id"], {})
    return rows


def _facts(repo, ids: list[int]) -> dict[int, dict]:
    from ..crafting.madecredit import item_facts
    if not ids:
        return {}
    items = repo.items(ids)
    q = ",".join("?" * len(ids))
    cat = {r["item_id"]: r for r in repo.query(
        f"SELECT item_id, class_id, subclass_id, quality, item_level FROM catalog_item WHERE item_id IN ({q})", ids)}
    return {i: item_facts(items.get(i), cat.get(i)) for i in ids}


def _cost_bases(svc, events: list[dict], lookback_days: int, market: str | None) -> dict[int, dict]:
    """de_id -> {'cost': copper or None, 'basis': craft|flip|purchase|market|unknown}."""
    from ..crafting.tracker import track as craft_track
    from ..flipping.tracker import track as flip_track
    repo = svc.repo
    out: dict[int, dict] = {}
    manual_unit: dict[int, float | None] = {}
    for name, fn in (("craft", craft_track), ("flip", flip_track)):
        try:
            d = fn(svc, lookback_days, value_open=False)
        except Exception as exc:  # noqa: BLE001 - no recipes / no mail yet: that tracker gives no basis
            log.warning("disenchant tracker: %s tracker unavailable: %r", name, exc)
            continue
        for x in d.get("de_removed") or []:
            if x.get("de_event_id") is not None and (x.get("qty") or 0) >= 1 and x.get("cost") is not None:
                out[x["de_event_id"]] = {"cost": int(x["cost"]), "basis": name}
        for x in d.get("removed") or []:
            if x.get("removal_id") is not None and x.get("cost") is not None and x.get("qty"):
                manual_unit[x["removal_id"]] = x["cost"] / x["qty"]
        _, covered = coverage(repo, name)
        for de_id, rid in covered.items():
            if de_id not in out and manual_unit.get(rid) is not None:
                out[de_id] = {"cost": round(manual_unit[rid] or 0), "basis": name}
    hist: dict[int, object] = {}
    for e in events:
        if e["de_id"] in out:
            continue
        iid, at = e.get("item_id"), e["occurred_at"]
        if not iid:
            out[e["de_id"]] = {"cost": None, "basis": "unknown"}
            continue
        p = repo.one("SELECT gross, quantity FROM auction_mail WHERE kind='purchase' AND item_id=? AND occurred_at<=? "
                     "AND gross>0 AND quantity>0 ORDER BY occurred_at DESC, mail_id DESC LIMIT 1", (iid, at))
        if p:
            out[e["de_id"]] = {"cost": round(p["gross"] / p["quantity"]), "basis": "purchase"}
            continue
        pp = None
        if market:
            from ..crafting.valuation import HistoricalProvider
            day = at // DAY_MS
            if day not in hist:
                hist[day] = HistoricalProvider(svc.h, market, at)
            variant = (e.get("item_key") or "").partition("|")[2] or None
            prov = hist[day]
            pp = prov.price(iid, variant) or (prov.price(iid) if variant else None)   # type: ignore[attr-defined]
        out[e["de_id"]] = {"cost": int(pp.value), "basis": "market"} if pp is not None and pp.value else \
            {"cost": None, "basis": "unknown"}
    return out


def _quotes(svc, market: str | None, mat_ids) -> dict[int, dict]:
    """mat -> {'unit' (sell quote), 'net' (after the cut), trust fields}; unit None: no price."""
    from ..fees import cut_rate
    out: dict[int, dict] = {}
    if not market:
        return {m: {"unit": None, "net": None, "conf": None, "age": None, "basis": "none", "flags": ["no_price"]}
                for m in mat_ids}
    cut = cut_rate(svc.house_type(market))
    for m in mat_ids:
        try:
            q = svc.sell_quote(market, m)
        except Exception as exc:  # noqa: BLE001 - one material without data must not stop the page
            log.warning("disenchant tracker: no quote for %s: %r", m, exc)
            q = None
        f = q.fields() if q is not None else {}
        f.pop("quote", None)
        unit = q.value if q is not None else None
        out[m] = {"unit": unit, "net": round(unit * (1 - cut)) if unit else None, "conf": f.get("conf"),
                  "age": f.get("age"), "basis": f.get("basis") or "none", "flags": f.get("flags") or []}
    return out


def _sales(repo, events: list[dict]) -> dict[int, dict[int, dict]]:
    """Match sales of the materials (auction mail) to the disenchanted units, oldest first; a sale only
    takes units received before it. -> de_id -> mat -> {'sold': units, 'got': copper after the cut}."""
    pools: dict[int, list] = defaultdict(list)
    for e in events:
        for mid, q in sorted(e["mats"].items()):
            pools[mid].append([e["de_id"], e["occurred_at"], q])
    out: dict[int, dict[int, dict]] = defaultdict(dict)
    if not pools:
        return out
    ids = sorted(pools)
    first = min(e["occurred_at"] for e in events)
    q = ",".join("?" * len(ids))
    sales = repo.query(
        f"SELECT occurred_at, item_id, quantity, gross, cut, deposit, net FROM auction_mail WHERE kind='sale' "
        f"AND item_id IN ({q}) AND occurred_at>=? AND quantity>0 ORDER BY occurred_at, mail_id", ids + [first])
    for s in sales:
        got = _proceeds(s)
        if got is None:
            continue
        unit = got / s["quantity"]
        left = s["quantity"]
        for lot in pools[s["item_id"]]:
            if left <= 0 or lot[1] > s["occurred_at"]:
                break
            if lot[2] <= 0:
                continue
            take = min(left, lot[2])
            lot[2] -= take
            left -= take
            r = out[lot[0]].setdefault(s["item_id"], {"sold": 0, "got": 0.0})
            r["sold"] += take
            r["got"] += take * unit
    return out


def _band_key(b: dict | None) -> str | None:
    return (b.get("band_id") if b else None) or None


def _summary(rows: list[dict]) -> dict:
    """Totals of event rows: count, cost, realised / projected value, profit and ROI (separately)."""
    known = [r for r in rows if r["cost"] is not None]
    cost = sum(r["cost"] for r in known)
    cost_sold = sum(r["cost"] * r["sold_share"] for r in known)
    realised = sum(r["realised"] for r in rows)
    projected = sum(r["projected"] for r in rows)
    r_known = sum(r["realised"] for r in known)
    p_known = sum(r["projected"] for r in known)
    rp = round(r_known - cost_sold) if known else None
    pp = round(r_known + p_known - cost) if known else None
    mats: dict[int, int] = defaultdict(int)
    for r in rows:
        for m in r["mats"]:
            mats[m["item_id"]] += m["qty"]
    return {"count": len(rows), "cost": cost, "cost_known": len(known),
            "cost_estimated": sum(1 for r in known if r["basis"] == "market"),
            "cost_unknown": len(rows) - len(known), "item_unknown": sum(1 for r in rows if not r["item_id"]),
            "no_mats": sum(1 for r in rows if not r["mats"]),
            "realised": round(realised), "projected": round(projected), "value": round(realised + projected),
            "cost_sold": round(cost_sold), "realised_profit": rp,
            "realised_roi": round(rp / cost_sold, 4) if rp is not None and cost_sold else None,
            "projected_profit": pp, "projected_roi": round(pp / cost, 4) if pp is not None and cost else None,
            "unpriced": sum(1 for r in rows if r["unpriced"]), "mats": dict(mats)}


def my_rates(svc) -> dict:
    """The "My disenchant rates" panel: per band your rates (last LOOKBACK_DAYS) next to typical, the counts,
    a confidence note and which rates every disenchant value uses (disenchanting/rates.py)."""
    from .rates import K, LOOKBACK_DAYS, rated_table_for, settings
    st = settings(svc.repo)
    t = rated_table_for(svc.repo, svc.clock())
    ids = sorted({m for o in t.obs.values() for m in o["units"]} | {m for b in t.obs for m, _ in t.base.mats.get(b) or []})
    names = svc.names([str(i) for i in ids]) if ids else {}
    from ..market.disenchant import table_label
    return {"use_mine": st["use_mine"], "min_n": st["min_n"], "k": K, "lookback_days": LOOKBACK_DAYS,
            "typical": table_label(t), "bands": t.summary(names),
            "note": f"From {st['min_n']} disenchants in a band your rates are used alone; below that they are blended "
                    f"with typical (your weight n / (n + {K})). Rates are averages: one disenchant can give more or less."}


def track(svc, days: int = 60, character: str | None = None, basis: str | None = None) -> dict:
    """character / basis: only the disenchants of that character / with that cost basis (the page's filters;
    cost bases are worked out on all of them first, so a filter never changes a disenchant's cost)."""
    from ..market.disenchant import ClassicDisenchantTable, table_for
    repo = svc.repo
    now = svc.clock()
    days = max(1, min(int(days), 365))
    span = max(days, max(WINDOWS))
    events = _events(repo, now - span * DAY_MS)
    market = svc.default_market() or next((r["market_id"] for r in repo.query(
        "SELECT market_id FROM market WHERE provisional=0 ORDER BY market_id LIMIT 1")), None)
    bases = _cost_bases(svc, events, span + 60, market) if events else {}
    mat_ids = sorted({m for e in events for m in e["mats"]})
    quotes = _quotes(svc, market, mat_ids)
    sold = _sales(repo, events)
    item_ids = sorted({e["item_id"] for e in events if e.get("item_id")})
    facts = _facts(repo, item_ids)
    table = table_for(repo)
    from .rates import settings as rate_settings
    min_n = rate_settings(repo)["min_n"]
    names = svc.names([str(i) for i in item_ids + mat_ids] + [e["item_key"] for e in events if e.get("item_key")])

    rows: list[dict] = []
    for e in events:
        f = dict(facts.get(e["item_id"]) or {}) if e.get("item_id") else {}
        if e.get("quality") is not None:
            f["quality"] = e["quality"]
        if e.get("item_level"):
            f["item_level"] = e["item_level"]
        band = table.band(f) if f else None
        expected = dict(table.mats.get(band["band_id"]) or []) if band else {}
        b = bases.get(e["de_id"]) or {"cost": None, "basis": "unknown"}
        mats, realised, projected, unpriced, q_all, q_sold, units, units_sold = [], 0.0, 0.0, [], 0.0, 0.0, 0, 0
        for mid, qty in sorted(e["mats"].items()):
            s = sold.get(e["de_id"], {}).get(mid) or {"sold": 0, "got": 0.0}
            net = quotes.get(mid, {}).get("net")
            unsold = qty - s["sold"]
            realised += s["got"]
            if net:
                projected += unsold * net
                q_all += qty * net
                q_sold += s["sold"] * net
            elif unsold > 0:
                unpriced.append(mid)
            units += qty
            units_sold += s["sold"]
            mats.append({"item_id": mid, "name": names.get(str(mid)), "kind": mat_kind(mid), "qty": qty, "sold": s["sold"],
                         "got": round(s["got"]), "expected": round(expected[mid], 3) if mid in expected else None})
        share = (q_sold / q_all) if q_all else ((units_sold / units) if units else 0.0)
        exp_value = sum(per * (quotes.get(m, {}).get("net") or 0) for m, per in expected.items()) if expected else None
        exp_priced = bool(expected) and all(quotes.get(m, {}).get("net") for m in expected)
        rows.append({"de_id": e["de_id"], "at": e["occurred_at"], "character": e.get("char_name"),
                     "item_id": e.get("item_id"), "item_key": e.get("item_key"),
                     "name": (names.get(e["item_key"]) or names.get(str(e["item_id"]))) if e.get("item_id") else None,
                     "quality": f.get("quality"), "item_level": f.get("item_level"),
                     "band": _band_key(band), "band_label": (band.get("label") or band.get("band_id")) if band else None,
                     "cost": b["cost"], "basis": b["basis"], "basis_label": BASIS_LABEL[b["basis"]],
                     "estimated_cost": b["basis"] == "market", "mats": mats, "realised": round(realised),
                     "projected": round(projected), "sold_share": round(share, 4), "unpriced": unpriced,
                     "expected_value": round(exp_value) if exp_value is not None and exp_priced else None,
                     "mats_source": e.get("mats_source"), "complete": bool(e.get("complete"))})

    characters = sorted({r["character"] for r in rows if r["character"]})
    if character:
        rows = [r for r in rows if r["character"] == character]
    if basis in BASIS_LABEL:
        rows = [r for r in rows if r["basis"] == basis]

    def window(w: int) -> list[dict]:
        return [r for r in rows if r["at"] >= now - w * DAY_MS]

    sel = window(days)
    # per item (the selected window)
    by_item: dict[str, list[dict]] = defaultdict(list)
    for r in sel:
        by_item[r["item_key"] or "unknown"].append(r)
    items = []
    for key, rs in by_item.items():
        s = _summary(rs)
        r0 = rs[0]
        items.append({"item_key": None if key == "unknown" else key, "item_id": r0["item_id"],
                      "name": r0["name"] if key != "unknown" else None, "quality": r0["quality"],
                      "item_level": r0["item_level"], "band": r0["band_label"],
                      "bases": sorted({x["basis"] for x in rs}), "last": max(x["at"] for x in rs), **s,
                      "mats": [{"item_id": m, "name": names.get(str(m)), "kind": mat_kind(m), "qty": q}
                               for m, q in sorted(s["mats"].items(), key=lambda kv: -kv[1])]})
    items.sort(key=lambda i: (-i["count"], -(i["projected_profit"] if i["projected_profit"] is not None else -1e18)))

    # materials (the selected window): received, sold, unsold at the quote
    mats_out = []
    sel_ids = {r["de_id"] for r in sel}
    agg: dict[int, dict] = {}
    for r in sel:
        for m in r["mats"]:
            a = agg.setdefault(m["item_id"], {"qty": 0, "sold": 0, "got": 0})
            a["qty"] += m["qty"]
            a["sold"] += m["sold"]
            a["got"] += m["got"]
    for mid, a in sorted(agg.items(), key=lambda kv: -kv[1]["qty"]):
        qd = quotes.get(mid) or {}
        unsold = a["qty"] - a["sold"]
        mats_out.append({"item_id": mid, "name": names.get(str(mid)), "kind": mat_kind(mid), "qty": a["qty"],
                         "sold": a["sold"], "realised": a["got"], "unsold": unsold, "unit": qd.get("unit"),
                         "net_unit": qd.get("net"), "projected": unsold * qd["net"] if qd.get("net") else None,
                         "conf": qd.get("conf"), "age": qd.get("age"), "basis": qd.get("basis"), "flags": qd.get("flags")})

    # outcome rates per band vs the table's expected average (complete disenchants with materials only)
    bands: dict[str, dict] = {}
    for r in sel:
        if not r["band"] or not r["complete"] or not r["mats"]:
            continue
        b = bands.setdefault(r["band"], {"band": r["band"], "label": r["band_label"], "n": 0, "units": defaultdict(int),
                                         "hits": defaultdict(int), "value": 0.0, "expected_value": 0.0, "priced": True})
        b["n"] += 1
        for m in r["mats"]:
            b["units"][m["item_id"]] += m["qty"]
            b["hits"][m["item_id"]] += 1
            net = quotes.get(m["item_id"], {}).get("net")
            if net:
                b["value"] += m["qty"] * net
        if r["expected_value"] is None:
            b["priced"] = False
        else:
            b["expected_value"] += r["expected_value"]
    band_out = []
    for bk, b in bands.items():
        expected = dict(table.mats.get(bk) or [])
        n = b["n"]
        rows_m = []
        for mid in sorted(set(expected) | set(b["units"])):
            yours = b["units"].get(mid, 0) / n
            exp = expected.get(mid)
            rows_m.append({"item_id": mid, "name": names.get(str(mid)) or svc.names([str(mid)]).get(str(mid)),
                           "kind": mat_kind(mid), "yours": round(yours, 3), "typical": round(exp, 3) if exp is not None else None,
                           "rate": round(b["hits"].get(mid, 0) / n, 3),
                           "ratio": round(yours / exp, 3) if exp else None})
        kinds = {}
        for k, ids in KINDS:
            y = sum(b["units"].get(m, 0) for m in ids) / n
            t = sum(per for m, per in expected.items() if m in ids)
            if y or t:
                kinds[k] = {"yours": round(y, 3), "typical": round(t, 3),
                            "rate": round(sum(1 for r in sel if r["band"] == bk and r["complete"] and
                                              any(m["item_id"] in ids for m in r["mats"])) / n, 3)}
        band_out.append({"band": bk, "label": b["label"], "n": n, "enough": n >= min_n, "mats": rows_m,
                         "kinds": kinds, "value_per": round(b["value"] / n),
                         "expected_per": round(b["expected_value"] / n) if b["priced"] else None,
                         "luck": round(b["value"] / b["expected_value"], 3) if b["priced"] and b["expected_value"] else None})
    band_out.sort(key=lambda b: -b["n"])

    events_out = sorted(sel, key=lambda r: -r["at"])
    return {"my_rates": my_rates(svc), 

        "days": days, "market": market, "summary": _summary(sel), "characters": characters,
        "filters": {"character": character or None, "basis": basis if basis in BASIS_LABEL else None},
        "windows": {str(w): _summary(window(w)) for w in WINDOWS},
        "items": items, "materials": mats_out, "bands": band_out, "events": events_out[:LIMIT_EVENTS],
        "events_total": len(events_out), "min_band_n": min_n, "basis_labels": BASIS_LABEL,
        "table": ("Classic disenchant table (built in; Forever may differ)" if isinstance(table, ClassicDisenchantTable)
                  else "Everloot's player-reported disenchant results (Classic table where they have none)"),
        "selected": len(sel_ids),
        "notes": ["disenchants from the addon (0.14.0+): each successful Disenchant cast, the item it targeted when the "
                  "client said which, and the materials from the loot window (else the loot messages)",
                  "cost: the Craft / Flip Tracker's cost when the item came from one of your crafts or AH purchases "
                  "(that unit leaves the tracker as 'disenchanted'), else your last AH purchase of it, else its 30-day "
                  "median then (estimated)",
                  "realised: sales of the materials (your auction mail), matched to your disenchanted units oldest first",
                  "projected: unsold materials at the sell quote now after the AH cut: an estimate, not a guarantee",
                  f"your rates are shown beside the table's typical rates from {min_n} disenchants per band; "
                  "My disenchant rates: what every disenchant value in the app and the game uses for each band"],
    }
