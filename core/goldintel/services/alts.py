"""Opportunities between your characters: gold you already hold but aren't using (docs/ALT_OPPORTUNITIES.md).

Three kinds, all from the inventory the addon exports (inventory_snapshot: bags, bank, reagent bank, mail; each
character's latest record per place):

- mats_to_alt: materials one character holds that another character's known recipes turn into more gold than
  selling the materials would. The craft is priced by the crafting engine (services/crafting.py, the alt's known
  recipes at the alt's house); the held materials count at their OPPORTUNITY COST (what they would sell for after
  the cut, or their vendor price if higher), never at zero. Materials the holder doesn't have are bought at the
  engine's buy price. Same region and realm only; same faction = mail; the other faction = through the Neutral
  house (its 15% cut taken off), labelled speculative (another player can buy the listing).
- wrong_house: stock held on one character that sells for more at another house the player reaches, net of the
  cut at both houses and, for the other faction's house, the Neutral cut of the transfer. The pairing and the
  destination price follow the Neutral <-> Faction logic (services/crossah.house_pairs, flipping/crossah: the
  destination sells at the LOWER of its cheapest kept listing and its 30-day median; quantity capped at your share
  of its sales over SELL_HORIZON_DAYS; demand_marker for the days to sell).
- idle_stock: items held at least IDLE_DAYS (inventory_health.AGED_DAYS) with no listing of yours, at a house
  with measured sales: the expected gold a day from selling them (your share of the house's low-end sales).

Every row: characters, steps, net profit after fees (or net proceeds for idle stock, which is not profit), conf,
data age, evidence class, transfer assumptions and time (your measured actions only: docs/TIME_MODEL.md). Missing
data stays None with a reason. Estimates, never guarantees. Nothing here acts in game: every step is yours.
"""
from __future__ import annotations

import logging
import math
from typing import Any

from ..fees import ah_cut, cut_rate
from ..inventory_health import AGED_DAYS

log = logging.getLogger(__name__)

DAY_MS = 86_400_000
IDLE_DAYS = AGED_DAYS                # held this long without a listing = idle (the Stock Health "aged" rule)
MIN_EDGE = 0.05                      # wrong house: the other house must pay at least 5% more per unit (a rule)
HELD = ("bags", "bank", "reagentbank", "mail")
KINDS = ("mats_to_alt", "wrong_house", "idle_stock")
LABELS = {"mats_to_alt": "Materials to an alt's profession", "wrong_house": "Stock on the wrong house",
          "idle_stock": "Idle stock"}
MAIL_STACKS = 12                     # attachments per mail (the addon's Send to <crafter> button: Extras.lua)
POSTAGE_NOTE = ("postage: not verified for Forever and not recorded by the addon, so not taken off the net "
                "(the net is before postage)")


# ── what you hold ───────────────────────────────────────────────────────────
def inventory_status(repo) -> dict:
    """Whether the database has any inventory from the addon: {available, reason, characters, rows, newest_at}."""
    try:
        r = repo.one("SELECT COUNT(*) n, COUNT(DISTINCT character_id) c, MAX(observed_at) t FROM inventory_snapshot")
    except Exception as e:  # noqa: BLE001 - an old or stub database: unavailable, said so
        return {"available": False, "reason": f"inventory could not be read ({str(e)[:80]})", "characters": 0,
                "rows": 0, "newest_at": None}
    n = int((r or {}).get("n") or 0)
    if not n:
        return {"available": False, "characters": 0, "rows": 0, "newest_at": None,
                "reason": "no inventory from the addon yet: log in on each character with the addon (bags; open "
                          "the bank and mailbox once) and import, then this page can compare your characters"}
    return {"available": True, "reason": None, "characters": int(r["c"]), "rows": n, "newest_at": r["t"]}


def holdings(repo, now: int) -> dict[int, dict[int, dict]]:
    """character -> item -> {qty (held: bags, bank, reagent bank, mail), on_ah, observed_at, held_since}.
    held_since: the start of the unbroken run of the item's records in a place where it is held now (per place;
    an item that moved place counts from the move: conservative). It is "at least since": records start when the
    addon did."""
    snaps: dict[tuple[int, str], dict[int, dict[int, int]]] = {}
    for r in repo.query("SELECT character_id c, location l, item_id i, quantity q, observed_at t FROM inventory_snapshot"):
        snaps.setdefault((int(r["c"]), r["l"]), {}).setdefault(int(r["t"]), {})[int(r["i"])] = int(r["q"])
    out: dict[int, dict[int, dict]] = {}
    for (cid, loc), by_t in snaps.items():
        times = sorted(by_t, reverse=True)
        latest = by_t[times[0]]
        for iid, q in latest.items():
            e = out.setdefault(cid, {}).setdefault(iid, {"qty": 0, "on_ah": 0, "observed_at": 0, "held_since": None,
                                                         "places": {}})
            e["observed_at"] = max(e["observed_at"], times[0])
            if loc == "auctions":
                e["on_ah"] += q
                continue
            e["qty"] += q
            e["places"][loc] = q
            since = times[0]
            for t in times[1:]:
                if iid not in by_t[t]:
                    break
                since = t
            e["held_since"] = since if e["held_since"] is None else min(e["held_since"], since)
    return out


def _listed(repo, now: int) -> set[tuple[int, int]]:
    """(character, item) with an auction of yours that is still active (own_auction, status 0, not ended)."""
    from ..alerts import MAX_AUCTION_MS
    out: set[tuple[int, int]] = set()
    try:
        for r in repo.query("SELECT character_id c, item_id i, time_left_s s, seen_at t FROM own_auction WHERE status=0"):
            left = (r["s"] or 0) * 1000 or MAX_AUCTION_MS
            if (r["t"] or 0) + min(left, MAX_AUCTION_MS) >= now:
                out.add((int(r["c"]), int(r["i"])))
    except Exception as e:  # noqa: BLE001 - no table: nothing known to be listed (the inventory's 'auctions' still counts)
        log.warning("alts: your auctions not read (%s)", e)
    return out


# ── characters and the houses they reach ───────────────────────────────────
def characters(svc) -> dict[int, dict]:
    """Each character: label, region, realm, faction, the houses it can trade at (services characters_at, the
    one rule) among houses with any price data, and its home house."""
    from ..markets import realm_slug
    repo = svc.repo
    labels = svc._char_labels()
    priced = {r["market_id"] for r in repo.query("SELECT DISTINCT market_id FROM price_daily")}
    markets = [r["market_id"] for r in repo.query("SELECT market_id FROM market ORDER BY market_id") if r["market_id"] in priced]
    at = {m: svc.characters_at(m) for m in markets}
    out: dict[int, dict] = {}
    for c in repo.query("SELECT character_id, name, region, realm, faction, home_market_id FROM character"):
        cid = int(c["character_id"])
        houses = [m for m in markets if cid in at[m] and not getattr(repo.get_market(m), "provisional", False)]
        home = c["home_market_id"] if c["home_market_id"] in houses else None
        if home is None:
            fac = [m for m in houses if svc.house_type(m) == "faction"]
            home = fac[0] if len(fac) == 1 else (houses[0] if len(houses) == 1 else None)
        realm = str(c["realm"] or "").split("#")[0]
        out[cid] = {"id": cid, "name": labels.get(cid, c["name"]), "region": c["region"], "realm": realm,
                    "realm_slug": realm_slug(realm) if realm else None, "faction": c["faction"], "houses": houses,
                    "home": home}
    return out


def same_realm(a: dict, b: dict) -> tuple[bool, str | None]:
    """Can items move between the two characters? -> (allowed, assumption or refusal reason)."""
    if a["region"] != b["region"]:
        return False, "different regions"
    if a["realm_slug"] and b["realm_slug"]:
        return (True, None) if a["realm_slug"] == b["realm_slug"] else (False, "different realms")
    return True, "realm not recorded for a character: the same realm is assumed"


def route(a: dict, b: dict) -> dict:
    """How items get from a to b: mail (same faction), the Neutral house (the other faction), or mail assumed."""
    fa, fb = a["faction"], b["faction"]
    if fa in ("alliance", "horde") and fb in ("alliance", "horde"):
        if fa == fb:
            return {"method": "mail", "speculative": False, "note": "same faction: mail"}
        return {"method": "neutral_ah", "speculative": True,
                "note": "the other faction: list at the Neutral house with one character and buy it back with the "
                        "other; the Neutral cut (15%) is lost and another player can buy the listing first"}
    return {"method": "mail", "speculative": False, "note": "a character's faction is not recorded: mail (same "
                                                           "faction) is assumed"}


# ── prices ──────────────────────────────────────────────────────────────────
class Pricer:
    """Per house: the analysis (market/analysis) and the shared trust model (market/quote) of each item, once."""

    def __init__(self, svc, now: int) -> None:
        self.svc, self.now = svc, now
        self._a: dict = {}
        self._tm: dict = {}

    def analysis(self, market: str, item_id: int):
        k = (market, item_id)
        if k not in self._a:
            from ..market.analysis import analyse_item
            self._a[k] = analyse_item(self.svc.repo, self.svc.h, market, str(item_id), self.now)
        return self._a[k]

    def sell_quote(self, market: str, item_id: int):
        from ..market.quote import TrustModel
        tm = self._tm.get(market)
        if tm is None:
            tm = self._tm[market] = TrustModel(self.svc.repo, self.svc.h, market, self.now)
        tm._a.setdefault(str(item_id), self.analysis(market, item_id))
        return tm.sell_price(str(item_id))

    def net_unit(self, market: str, item_id: int) -> dict[str, Any]:
        """What one unit sells for at this house after its cut (the trust model's sell price): {unit, net, cut_rate,
        conf, age_s, observed_at, basis, flags} or {net: None, reason}."""
        q = self.sell_quote(market, item_id)
        if q.value is None:
            return {"net": None, "reason": q.label or "no price"}
        rate = cut_rate(self.svc.house_type(market))
        return {"unit": q.value, "net": q.value - math.ceil(q.value * rate), "cut_rate": rate, "conf": q.confidence,
                "age_s": q.age_s, "observed_at": q.observed_at, "basis": q.basis, "flags": list(q.flags)}

    def dest_unit(self, market: str, item_id: int) -> tuple[int | None, str]:
        """The price to sell at another house, by the Neutral <-> Faction rule (flipping/crossah.evaluate_cross):
        the lower of its cheapest kept listing (live) and its 30-day median (enough history)."""
        from ..flipping.crossah import MIN_HISTORY_FOR_MEDIAN
        a = self.analysis(market, item_id)
        cands = []
        low = a.current_min_kept or a.current_min
        if a.live and low:
            cands.append((low, "matches the current lowest listing"))
        if a.hist_median_30d and a.days_of_history >= MIN_HISTORY_FOR_MEDIAN:
            cands.append((a.hist_median_30d, f"30-day median ({a.days_of_history} days of data)"))
        if not cands:
            return None, "no current or historical price"
        if any(f.code == "possible_manipulation" for f in a.flags):
            return None, "possible manipulation"
        if len(cands) == 1 and a.days_of_history < MIN_HISTORY_FOR_MEDIAN and (a.listings or 0) <= 2:
            return None, f"sell price not verified: only {a.listings or 0} listing(s) and too little history"
        return min(cands, key=lambda c: c[0])


def _age_s(*obs: int | None, now: int) -> int | None:
    ts = [o for o in obs if o]
    return max(0, (now - min(ts)) // 1000) if ts else None


def _evidence_class(*, speculative: bool, estimate: bool) -> str:
    return "speculative" if speculative else ("estimate" if estimate else "calculated")


def _p10(profit: int, cost: int, conf: float, vol: float | None, days: float) -> int:
    from .opportunities import worst_case      # the board's worst likely profit (about the 10th percentile)
    return worst_case(profit, cost, conf, vol, days)


# ── time (your measured actions only: timing.py) ───────────────────────────
def _time(model, plan: list[tuple]) -> dict:
    """plan: [(step, count or None, Measure or None[, index of the row's step it belongs to])]: Measure None = a
    step the time model never measures."""
    if model is None:
        return {"minutes": None, "reason": "no time model: your records were not read", "steps": [], "estimate": False}
    steps, total, est = [], 0.0, False
    for item in plan:
        step, count, m = item[0], item[1], item[2]
        if m is None:
            return {"minutes": None, "reason": f"{step}: not measured (the addon does not time it)", "steps": [],
                    "estimate": False}
        if m.seconds is None:
            return {"minutes": None, "reason": f"{step}: {m.reason or 'not measured'}", "steps": [], "estimate": False}
        if count is None:
            return {"minutes": None, "reason": f"{step}: the number of presses is not known (commodity or not)",
                    "steps": [], "estimate": False}
        total += count * float(m.seconds)
        est = est or bool(m.estimate)
        steps.append({"step": step, "count": count, "seconds_each": float(m.seconds), "n": m.n, "basis": m.basis,
                      **({"for_step": item[3]} if len(item) > 3 else {})})
    return {"minutes": round(total / 60.0, 2), "reason": None, "steps": steps, "estimate": est,
            "basis": "your timed actions (docs/TIME_MODEL.md)"}


def _add(steps: list[dict], plan: list[tuple], step: dict, timed: list[tuple]) -> None:
    """A row step and the timed presses it takes (tagged with the step's index, for the planner)."""
    steps.append(step)
    plan.extend((*t, len(steps) - 1) for t in timed)


def _presses(com: bool | None, units: int) -> int | None:
    from ..timing import _presses as presses
    return presses(com, units)


# ── the three kinds ────────────────────────────────────────────────────────
def _mats_to_alt(svc, chars, held, pricer, model, com, now, skipped) -> list[dict]:
    rows: list[dict] = []
    knows: dict[int, set[int]] = {}
    for r in svc.repo.query("SELECT character_id, recipe_id FROM character_recipe"):
        knows.setdefault(int(r["character_id"]), set()).add(int(r["recipe_id"]))
    info_cache: dict[int, dict] = {}

    def vendor_sell(i: int) -> int | None:
        if i not in info_cache:
            info_cache.update(svc.repo.items([i]))
        return (info_cache.get(i) or {}).get("vendor_sell") or None

    crafted: dict[tuple[int, str], list[dict]] = {}
    for bid, b in chars.items():
        if not knows.get(bid):
            continue
        if not b["home"]:
            skipped["no home house known for the crafter"] = skipped.get("no home house known for the crafter", 0) + 1
            continue
        key = (bid, b["home"])
        if key not in crafted:
            try:
                crafted[key] = [r for r in svc.crafting(b["home"], character_id=bid)["all"] if r.get("complete")]
            except Exception as e:  # noqa: BLE001 - a crafting failure leaves this crafter out, said so
                skipped[f"crafting not priced ({str(e)[:60]})"] = skipped.get(f"crafting not priced ({str(e)[:60]})", 0) + 1
                crafted[key] = []
        for aid, a in chars.items():
            if aid == bid or not held.get(aid):
                continue
            ok, why = same_realm(a, b)
            if not ok:
                skipped[f"not transferable: {why}"] = skipped.get(f"not transferable: {why}", 0) + 1
                continue
            rt = route(a, b)
            have = held[aid]
            for row in crafted[key]:
                if row["recipe_id"] in knows.get(aid, set()):
                    continue                         # the holder crafts it itself: the Crafting page covers that
                regs = row["reagents"]
                mine = [g for g in regs if (have.get(g["item_id"]) or {}).get("qty", 0) >= g["quantity"]]
                if not mine:
                    continue
                n = min(have[g["item_id"]]["qty"] // g["quantity"] for g in mine)
                out_qty = (row["outputs"][0]["expected_qty"] if row.get("outputs") else 1) or 1
                theoretical = False
                sz, sh = row.get("demand_sizing"), row.get("demand_share")
                from ..flipping.crossah import SELL_HORIZON_DAYS
                if sz:
                    cap = math.floor((sh or 0.25) * sz * SELL_HORIZON_DAYS / out_qty)
                    if cap <= 0:
                        skipped["too little demand for the product"] = skipped.get("too little demand for the product", 0) + 1
                        continue
                    n = min(n, cap)
                else:
                    theoretical = True
                # the held materials at their opportunity cost: sold where the holder sells (its home house)
                opp_total, unpriced = 0, None
                opp_lines: list[dict[str, Any]] = []
                opp_conf: list[float] = []
                opp_obs: list[int | None] = []
                for g in mine:
                    need = g["quantity"] * n
                    v: dict[str, Any] = (pricer.net_unit(a["home"], g["item_id"]) if a["home"]
                                         else {"net": None, "reason": "no home house"})
                    vs = vendor_sell(g["item_id"])
                    unit: int | None = v.get("net")
                    basis = "AH after the cut"
                    if vs is not None and (unit is None or vs > unit):
                        unit, basis = vs, "vendor price"
                    if unit is None:
                        unpriced = g["item_id"]
                        break
                    opp_total += unit * need
                    opp_lines.append({"item_id": g["item_id"], "quantity": need, "unit": unit, "basis": basis,
                                      "house": a["home"] if basis.startswith("AH") else "vendor"})
                    if v.get("conf") is not None and basis.startswith("AH"):
                        opp_conf.append(v["conf"])
                        opp_obs.append(v.get("observed_at"))
                if unpriced is not None:
                    skipped["a held material has no sell value (opportunity cost unknown)"] = \
                        skipped.get("a held material has no sell value (opportunity cost unknown)", 0) + 1
                    continue
                mine_ids = {g["item_id"] for g in mine}
                buy_lines = [{"item_id": g["item_id"], "quantity": g["quantity"] * n, "unit": g["unit_cost"],
                              "total": g["unit_cost"] * g["quantity"] * n} for g in regs if g["item_id"] not in mine_ids]
                buy = sum(x["total"] for x in buy_lines)
                revenue = int(row["net_revenue"]) * n
                transfer_cost, transfer_note = None, POSTAGE_NOTE
                neu: str | None = None
                if rt["method"] == "neutral_ah":
                    neu = next((m for m in a["houses"] if svc.house_type(m) == "neutral"), None)
                    if neu is None:
                        skipped["other faction and no Neutral house reachable"] = \
                            skipped.get("other faction and no Neutral house reachable", 0) + 1
                        continue
                    gross = sum(x["unit"] * x["quantity"] for x in opp_lines)
                    transfer_cost = ah_cut(gross, "neutral", _fees())[0]
                    transfer_note = (f"Neutral cut on relisting the materials at their value ({gross}c): {transfer_cost}c; "
                                     "deposit not included (unknown)")
                profit = revenue - opp_total - buy - (transfer_cost or 0)
                if profit <= 0:
                    continue
                conf = round(min([float(row.get("conf") or row.get("confidence") or 0)] + opp_conf), 3)
                days = float(row.get("est_days_to_sell") or 1.0) * n
                steps: list[dict] = []
                plan: list[tuple] = []
                stacks = len(mine)
                mg = model.get if model else (lambda _k: None)
                if buy_lines:
                    bp = sum(_presses(com.get(x["item_id"]), x["quantity"]) or 0 for x in buy_lines) \
                        if all(com.get(x["item_id"]) is not None for x in buy_lines) else None
                    _add(steps, plan, {"phase": "ah", "where": b["home"], "character": b["name"], "presses": bp,
                                       "one_press_each": True, "text": f"{b['name']}: buy the other materials"},
                         [("buy", bp, mg("buy"))])
                if rt["method"] == "mail":
                    mails = math.ceil(stacks / MAIL_STACKS)
                    _add(steps, plan, {"phase": "mailbox", "where": "mailbox", "character": a["name"], "presses": mails,
                                       "text": f"{a['name']}: mail the materials to {b['name']} ({mails} mail(s))"},
                         [("mail_send", mails, None)])
                    _add(steps, plan, {"phase": "mailbox", "where": "mailbox", "character": b["name"], "presses": mails,
                                       "text": f"{b['name']}: take the mail"}, [("mail", mails, mg("mail"))])
                else:
                    _add(steps, plan, {"phase": "ah", "where": neu, "character": a["name"], "presses": stacks,
                                       "one_press_each": True,
                                       "text": f"{a['name']}: list the materials at the Neutral house at their value"},
                         [("post", stacks, mg("post"))])
                    _add(steps, plan, {"phase": "ah", "where": neu, "character": b["name"], "presses": stacks,
                                       "one_press_each": True,
                                       "text": f"{b['name']}: buy those listings back at the Neutral house"},
                         [("buy", stacks, mg("buy")), ("mail", stacks, mg("mail"))])
                out_id = row["outputs"][0]["item_id"] if row.get("outputs") else None
                posts = _presses(com.get(out_id), math.ceil(out_qty * n)) if out_id else None
                _add(steps, plan, {"phase": "craft", "where": "craft", "character": b["name"], "presses": n,
                                   "text": f"{b['name']}: craft {n}x {row['name']}"},
                     [("craft", n, model.cast(row["recipe_id"]) if model else None)])
                _add(steps, plan, {"phase": "post", "where": b["home"], "character": b["name"], "presses": posts,
                                   "one_press_each": True, "text": f"{b['name']}: post the {row['name']} at the home house"},
                     [("post", posts, mg("post")), ("mail", posts, mg("mail"))])
                assumptions = [rt["note"], transfer_note,
                               "held materials count at what they would sell for after the cut (or their vendor "
                               "price if higher) at the holder's home house: the gain is over selling them",
                               "the craft's revenue and the bought materials are the Crafting page's figures",
                               "deposit: as the Crafting page (excluded where unknown)"]
                if why:
                    assumptions.append(why)
                if theoretical:
                    assumptions.append("theoretical: no demand estimate for the product, so nothing says this many sell")
                cost_basis = opp_total + buy + (transfer_cost or 0)
                rows.append({
                    "id": f"mats_to_alt:{aid}>{bid}:{row['recipe_id']}", "kind": "mats_to_alt",
                    "label": LABELS["mats_to_alt"], "name": row["name"], "recipe_id": row["recipe_id"],
                    "profession": row.get("profession"), "crafts": n,
                    "characters": [{"id": aid, "name": a["name"], "role": "holds the materials"},
                                   {"id": bid, "name": b["name"], "role": "crafts and sells"}],
                    "houses": sorted({h for h in (b["home"], neu if rt["method"] == "neutral_ah" else None) if h}),
                    "uses": [[aid, g["item_id"]] for g in mine],
                    "steps": steps, "transfer": {**rt, "cost": transfer_cost, "cost_note": transfer_note},
                    "net_profit": profit, "p10": _p10(profit, cost_basis, conf, row.get("volatility"), days),
                    "capital": buy, "opportunity_cost": opp_total,
                    "calculation": {"revenue_net": revenue, "held_at_opportunity_cost": opp_lines, "bought": buy_lines,
                                    "transfer_cost": transfer_cost,
                                    "formula": "crafts x the recipe's net revenue - held materials at their value - "
                                               "bought materials - transfer cost"},
                    "days": round(days, 2), "conf": conf,
                    "data_age_s": _age_s(row.get("data_as_of"), *opp_obs, now=now),
                    "inventory_age_s": _age_s(*(have[g["item_id"]]["observed_at"] for g in mine), now=now),
                    "evidence_class": _evidence_class(speculative=rt["speculative"], estimate=theoretical),
                    "flags": sorted(set(row.get("flags") or []) | ({"theoretical"} if theoretical else set())),
                    **{k: row[k] for k in ("demand_method", "demand_external") if row.get("demand_external")},
                    "time": _time(model, plan), "assumptions": assumptions})
    return rows


def _fees():
    from ..config import FEES
    return FEES


def _wrong_house(svc, chars, held, pricer, model, com, now, skipped) -> list[dict]:
    from ..flipping.crossah import SELL_HORIZON_DAYS, demand_marker
    from ..market.demand import share as dshare
    from ..market.demand import sizing
    rows: list[dict] = []
    for cid, c in chars.items():
        if not held.get(cid):
            continue
        if not c["home"]:
            skipped["no home house known for the character"] = skipped.get("no home house known for the character", 0) + 1
            continue
        neu = next((m for m in c["houses"] if svc.house_type(m) == "neutral"), None)
        # houses: carried by the same character, or (the other faction) through the Neutral house to an alt there
        dests: list[tuple[str, dict | None]] = [(m, None) for m in c["houses"] if m != c["home"]]
        for did, d in chars.items():
            if did == cid or not d["home"] or d["home"] in c["houses"] or not same_realm(c, d)[0]:
                continue
            if route(c, d)["method"] == "neutral_ah" and neu and all(x[0] != d["home"] for x in dests):
                dests.append((d["home"], d))
        if not dests:
            continue
        for iid, h in held[cid].items():
            if h["qty"] <= 0:
                continue
            home = pricer.net_unit(c["home"], iid)
            if home.get("net") is None:
                continue
            best = None
            for m, alt in dests:
                unit, basis = pricer.dest_unit(m, iid)
                if unit is None:
                    continue
                rate = cut_rate(svc.house_type(m))
                net = unit - math.ceil(unit * rate)
                tcut = 0
                if alt is not None:                  # relisted at the Neutral house at its value, bought back
                    n_val = pricer.net_unit(neu, iid) if neu else {}
                    t_unit = n_val.get("unit") or home["unit"]
                    tcut = math.ceil(t_unit * cut_rate("neutral"))
                edge = net - home["net"] - tcut
                if edge <= 0 or edge < MIN_EDGE * home["net"]:
                    continue
                a = pricer.analysis(m, iid)
                v = sizing(a.demand)
                theoretical = False
                if v:
                    units = min(h["qty"], int(dshare(a.demand) * v * SELL_HORIZON_DAYS + 1e-9))
                elif (a.demand or {}).get("units_per_day") is not None:
                    continue                          # measured: nothing sells there
                else:
                    theoretical = True
                    units = min(h["qty"], int((a.supply_units_typical or a.units or 0) * 0.5))
                if units <= 0:
                    continue
                if best is None or edge * units > best["edge"] * best["units"]:
                    best = {"market": m, "alt": alt, "unit": unit, "basis": basis, "net": net, "tcut": tcut,
                            "edge": edge, "units": units, "theoretical": theoretical, "a": a, "rate": rate}
            if best is None:
                continue
            m, alt, units, a = best["market"], best["alt"], best["units"], best["a"]
            gross_d = best["unit"] * units
            cut_d = ah_cut(gross_d, svc.house_type(m), _fees())[0]
            gross_h = home["unit"] * units
            cut_h = ah_cut(gross_h, svc.house_type(c["home"]), _fees())[0]
            tcut = best["tcut"] * units
            profit = (gross_d - cut_d) - (gross_h - cut_h) - tcut
            if profit <= 0:
                continue
            dm = demand_marker(a, units)
            conf = min(home.get("conf") or 0, a.confidence)
            if not a.live:
                conf *= 0.7                           # as crossah: no current scan of the house you sell to
            spec = alt is not None
            ppost = _presses(com.get(iid), units)
            steps: list[dict] = []
            plan: list[tuple] = []
            mg = model.get if model else (lambda _k: None)
            if alt is not None:
                tp = _presses(com.get(iid), units)
                _add(steps, plan, {"phase": "ah", "where": neu, "character": c["name"], "presses": tp,
                                   "one_press_each": True, "text": f"{c['name']}: list them at the Neutral house at their value"},
                     [("post", tp, mg("post"))])
                _add(steps, plan, {"phase": "ah", "where": neu, "character": alt["name"], "presses": tp,
                                   "one_press_each": True, "text": f"{alt['name']}: buy them back at the Neutral house"},
                     [("buy", tp, mg("buy")), ("mail", tp, mg("mail"))])
                seller = alt["name"]
            else:
                seller = c["name"]
            _add(steps, plan, {"phase": "post", "where": m, "character": seller, "presses": ppost, "one_press_each": True,
                               "text": f"{seller}: take {units} to {m} and post them ({best['basis']})"},
                 [("travel", 1, mg("travel")), ("post", ppost, mg("post")), ("mail", ppost, mg("mail"))])
            days = dm.get("days_to_sell") or float(SELL_HORIZON_DAYS)
            chars_out = [{"id": cid, "name": c["name"], "role": "holds the stock"}]
            if alt is not None:
                chars_out.append({"id": alt["id"], "name": alt["name"], "role": "sells at its faction house"})
            assumptions = [f"compared with selling at the home house ({c['home']}) at its sell price after its cut",
                           "the other house sells at the lower of its cheapest listing and its 30-day median "
                           "(the Neutral <-> Faction rule)",
                           "deposit excluded (formula unverified)", "prices can move while you travel"]
            if alt is not None:
                assumptions.append(route(c, alt)["note"])
            if best["theoretical"]:
                assumptions.append("theoretical: no demand evidence at that house; nothing says this many sell")
            rows.append({
                "id": f"wrong_house:{cid}:{iid}>{m}", "kind": "wrong_house", "label": LABELS["wrong_house"],
                "item_id": iid, "name": a.name, "qty": units, "held": h["qty"], "characters": chars_out,
                "houses": sorted({c["home"], m} | ({neu} if alt is not None and neu else set())), "uses": [[cid, iid]],
                "steps": steps, "transfer": {"method": "neutral_ah" if alt is not None else "carry",
                                             "cost": tcut if alt is not None else 0,
                                             "cost_note": ("Neutral cut on relisting to yourself" if alt is not None
                                                           else "carried in the bags of the same character: no transfer fee")},
                "net_profit": profit, "p10": _p10(profit, gross_h - cut_h, conf, a.volatility_30d, days),
                "capital": 0, "opportunity_cost": gross_h - cut_h,
                "calculation": {"home_house": c["home"], "home_unit": home["unit"], "home_cut": cut_h,
                                "sell_house": m, "sell_unit": best["unit"], "sell_basis": best["basis"],
                                "sell_cut": cut_d, "sell_cut_rate": best["rate"], "neutral_transfer_cut": tcut,
                                "formula": "(sell there - its cut) - (sell at home - its cut) - Neutral transfer cut"},
                "demand": dm, "days": round(days, 2), "conf": round(conf, 3),
                "data_age_s": _age_s(home.get("observed_at"), a.observed_at, now=now),
                "inventory_age_s": _age_s(h["observed_at"], now=now),
                "evidence_class": _evidence_class(speculative=spec, estimate=best["theoretical"]),
                "flags": (["theoretical"] if best["theoretical"] else []) + ([] if a.live else ["stale"]),
                "time": _time(model, plan), "assumptions": assumptions})
    return rows


def _idle(svc, chars, held, pricer, model, com, now, skipped) -> list[dict]:
    from ..market.demand import share as dshare
    from ..market.demand import sizing
    listed = _listed(svc.repo, now)
    rows: list[dict] = []
    for cid, c in chars.items():
        for iid, h in (held.get(cid) or {}).items():
            if h["qty"] <= 0 or h["held_since"] is None:
                continue
            days_held = (now - h["held_since"]) / DAY_MS
            if days_held < IDLE_DAYS:
                continue
            if h["on_ah"] or (cid, iid) in listed:
                continue
            best = None
            for m in c["houses"]:
                v = pricer.net_unit(m, iid)
                if v.get("net") is None or v["net"] <= 0:
                    continue
                a = pricer.analysis(m, iid)
                sz = sizing(a.demand)
                if not sz:
                    continue
                rate = sz * dshare(a.demand)
                gpd = v["net"] * min(h["qty"], rate)
                if best is None or gpd > best["gpd"]:
                    best = {"m": m, "v": v, "a": a, "rate": rate, "gpd": gpd}
            if best is None:
                skipped["idle, but no house with measured sales and a price"] = \
                    skipped.get("idle, but no house with measured sales and a price", 0) + 1
                continue
            m, v, a = best["m"], best["v"], best["a"]
            gross = v["unit"] * h["qty"]
            net = gross - ah_cut(gross, svc.house_type(m), _fees())[0]
            days = round(h["qty"] / best["rate"], 1)
            posts = _presses(com.get(iid), h["qty"])
            mg = model.get if model else (lambda _k: None)
            plan = [("post", posts, mg("post"), 0), ("mail", posts, mg("mail"), 0)]
            if m != c["home"]:
                plan.append(("travel", 1, mg("travel"), 0))
            rows.append({
                "id": f"idle_stock:{cid}:{iid}", "kind": "idle_stock", "label": LABELS["idle_stock"], "item_id": iid,
                "name": a.name, "qty": h["qty"], "characters": [{"id": cid, "name": c["name"], "role": "holds the stock"}],
                "houses": [m], "uses": [[cid, iid]], "held_since": h["held_since"], "days_held": round(days_held, 1),
                "steps": [{"phase": "post", "where": m, "character": c["name"], "presses": posts, "one_press_each": True,
                           "text": f"{c['name']}: post {h['qty']} at {m} (held {days_held:.0f} days, not listed)"}],
                "transfer": {"method": "none", "cost": 0, "cost_note": "sold by the character that holds it"},
                "net_profit": None, "net_profit_reason": "already yours: selling turns stock into gold; the gain over "
                                                         "holding is not a profit figure",
                "net_proceeds": net, "expected_gold_per_day": int(round(best["gpd"])),
                "p10": None, "capital": 0, "opportunity_cost": None, "days": days,
                "calculation": {"unit": v["unit"], "cut_rate": v["cut_rate"], "sales_per_day_you": round(best["rate"], 2),
                                "formula": "gold a day = net unit x min(units held, the house's low-end sales a day x "
                                           "your share); days = units / that rate"},
                "conf": round(min(v.get("conf") or 0, a.confidence), 3),
                "data_age_s": _age_s(v.get("observed_at"), now=now), "inventory_age_s": _age_s(h["observed_at"], now=now),
                "evidence_class": "estimate", "flags": ["estimate"] + v.get("flags", []),
                **_xs_keys(a.demand),
                "time": _time(model, plan),
                "assumptions": [f"held at least {days_held:.0f} days (records start when the addon did; a move between "
                                "bags and bank restarts the count)",
                                "sells at your share of the house's low-end sales a day (market/demand)",
                                "deposit excluded (formula unverified)"]})
    return rows


def alt_opportunities(svc, *, kinds: tuple[str, ...] = KINDS, character_ids: list[int] | None = None,
                      limit: int = 100) -> dict:
    """The payload of the three kinds. character_ids: only rows whose characters are all among these."""
    repo, now = svc.repo, int(svc.clock())
    bad = [k for k in kinds if k not in KINDS]
    if bad:
        raise ValueError(f"unknown kind(s): {', '.join(bad)}")
    inv = inventory_status(repo)
    base = {"generated_at": now, "inventory": inv, "kinds": list(kinds), "rows": [], "counts": {k: 0 for k in kinds},
            "skipped": {}, "characters": [], "time_model": None,
            "notes": ["Estimates, never guarantees: every row says what it rests on (evidence_class, conf, data age).",
                      "Nothing here acts in game: each step is yours, one hardware press per AH action.",
                      POSTAGE_NOTE]}
    if not inv["available"]:
        return {**base, "available": False, "unavailable_reason": inv["reason"], "counts": None, "total": None,
                "empty_reason": inv["reason"]}
    chars = characters(svc)
    if character_ids:
        want = {int(c) for c in character_ids}
        unknown = sorted(want - set(chars))
        if unknown:
            raise ValueError(f"unknown character id(s): {unknown}")
    held_all = holdings(repo, now)
    held = {cid: {i: e for i, e in items.items() if e["qty"] > 0 or e["on_ah"] > 0} for cid, items in held_all.items()}
    from .. import timing
    try:
        model = timing.measure(repo, now)
    except Exception:  # noqa: BLE001 - no records readable: times unknown, with the reason
        model = None
    ids = {i for items in held.values() for i in items}
    if "mats_to_alt" in kinds and repo.one("SELECT 1 x FROM character_recipe LIMIT 1"):
        ids |= {int(x["item_id"]) for x in repo.query("SELECT DISTINCT item_id FROM recipe_output")}
    try:
        from ..market.owned import commodity_status
        com = commodity_status(repo, ids, now)
    except Exception:  # noqa: BLE001
        com = {}
    pricer = Pricer(svc, now)
    names = svc.names({str(i) for i in ids}) if ids else {}
    rows: list[dict] = []
    skipped: dict[str, dict[str, int]] = {}
    fns = {"mats_to_alt": _mats_to_alt, "wrong_house": _wrong_house, "idle_stock": _idle}
    for k in kinds:
        sk: dict[str, int] = {}
        rows += fns[k](svc, chars, held, pricer, model, com, now, sk)
        skipped[k] = sk
    if character_ids:
        want = {int(c) for c in character_ids}
        rows = [r for r in rows if {c["id"] for c in r["characters"]} <= want]
    for r in rows:
        if r.get("name") is None and r.get("item_id") is not None:
            r["name"] = names.get(str(r["item_id"]))
    rows.sort(key=lambda r: (r["net_profit"] is None, -(r["net_profit"] or 0), -(r.get("expected_gold_per_day") or 0)))
    counts = {k: sum(1 for r in rows if r["kind"] == k) for k in kinds}
    shown = rows[:max(1, int(limit))]
    from ..market.demand import payload_credits      # the provider credit, when a row's sales rate is TSM's
    xs = payload_credits(shown, [r.get("demand") for r in shown])
    return {**base, **({"credits": xs} if xs else {}), "available": True, "unavailable_reason": None, "rows": rows[:max(1, int(limit))],
            "total": len(rows), "counts": counts, "skipped": skipped,
            "characters": [{k: c[k] for k in ("id", "name", "faction", "realm", "home", "houses")} for c in chars.values()],
            "time_model": model.summary() if model is not None else None,
            "empty_reason": None if rows else "no opportunity between your characters found in what they hold now",
            "inventory_observed_at": inv["newest_at"]}


def _xs_keys(d: dict | None) -> dict:
    from ..market.demand import external_keys
    return external_keys(d)
