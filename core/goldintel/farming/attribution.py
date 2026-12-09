"""Which farming session did a sale come from? (GI-096 follow-up, docs/REALIZED_GPH.md)

Computed on read from existing tables, nothing is stored:

- farming_session + farming_session_item: what a session looted (per item, per session: no per-loot
  time and no item variant, so a session's units exist "from its start");
- auction_mail: sales (what each paid after the AH cut), purchases (units you BOUGHT: never farming
  income), expired/cancelled returns (no change of ownership: they only show an item was listed);
- craft_log x recipe_reagent / recipe_output: units used in your crafts, and crafted units (never
  farming income: a crafted item's price is not the farmed material's price);
- de_event: disenchanted units;
- inventory_snapshot: what was already held before a session (stock of unknown origin) and what is
  still held now (unsold) as opposed to gone without a record (unknown);
- gold_transaction 'vendor_sale': vendor money (not itemised: a total per vendor visit).

Per item, every unit you are known to have got is a lot, in time order; a sale takes units from the
oldest lots that existed before it and are not older than MAX_SALE_AGE_DAYS, lots on the selling
character first (the same idea as the Flip Tracker's matching, flipping/tracker.py). Every unit taken
from a farming lot is one attributed sale with its mail id, session id and the rule that matched it.

Nothing is invented: a unit whose fate has no record is 'unknown', a session with no duration has no
GPH, and no figure is extrapolated when little of the loot is matched.
"""
from __future__ import annotations

import json
from bisect import bisect_right
from collections import defaultdict
from statistics import median
from typing import Any

HOUR_MS = 3_600_000
DAY_MS = 86_400_000

# A sale is only matched to loot at most this old. ASSUMPTION (not a game mechanic): it is the Flip
# Tracker's default look-back (60 days). Without a limit, units of an old session that left without a
# record (vendored, traded, used) would absorb a sale of the same item months later.
MAX_SALE_AGE_DAYS = 60
# own sale mails of an item needed before its unsold units are valued at your own price (judgement)
MIN_OWN_SALES = 3
CONFIDENCE_HIGH, CONFIDENCE_MEDIUM = 0.7, 0.4

# rule -> (weight in the confidence, what it means). The weights are judgement, not measured.
RULES: dict[str, tuple[float, str]] = {
    "only_lot_same_character": (1.0, "the session's units were the only known units of this item, and the "
                                     "farming character sold them"),
    "fifo_same_character": (0.8, "several lots of this item were open on the selling character; the oldest "
                                 "was taken first"),
    "only_lot_character_unknown": (0.9, "the only known units of this item; the session or the mail has no "
                                        "character recorded"),
    "fifo_character_unknown": (0.7, "several open lots, oldest first; the session or the mail has no character "
                                    "recorded"),
    "only_lot_other_character": (0.7, "another of your characters sold it: a transfer is inferred (mail "
                                      "between your characters is not recorded); it was the only known lot"),
    "fifo_other_character": (0.5, "another of your characters sold it (transfer inferred, not recorded) and "
                                  "several lots were open; the oldest was taken first"),
}
VENDOR_RULE = "vendor_during_session"

THEORETICAL_LABEL = "estimate: the loot at today's market price, assuming all of it sells"
REALISED_LABEL = "actual: coin looted + matched AH sales after the cut + vendor sales during the session − consumables"
PROJECTED_LABEL = ("estimate: realised so far + the units still held, at your own median sale price for the item × "
                   "your own share of listings that sold")


def _get(r: Any, key: str, default=None):
    try:
        v = r[key]
    except (KeyError, IndexError):
        return default
    return default if v is None else v


def _q(repo, sql: str, args=()) -> list:
    """A query that may not be answerable (an older database, a test double): no rows."""
    try:
        return list(repo.query(sql, args) or [])
    except Exception:  # noqa: BLE001 - a missing table means the signal is not available
        return []


def _sale_net(r) -> int | None:
    """What a sale earned: gross - cut; the refunded deposit is never income (GB-029). The Flip
    Tracker's rule (flipping/tracker._proceeds)."""
    from ..flipping.tracker import _proceeds
    v = _proceeds({"gross": _get(r, "gross"), "cut": _get(r, "cut"), "net": _get(r, "net"),
                   "deposit": _get(r, "deposit")})
    return None if v is None else int(v)


class _Inventory:
    """Units held account-wide at a time: per character and place, the latest snapshot at or before it."""

    def __init__(self, repo, items: list[int]) -> None:
        self.times: dict[tuple, list[int]] = defaultdict(list)
        for r in _q(repo, "SELECT DISTINCT character_id, location, observed_at FROM inventory_snapshot "
                          "ORDER BY observed_at"):
            self.times[(r["character_id"], r["location"])].append(r["observed_at"])
        self.qty: dict[tuple, int] = {}
        for i in range(0, len(items), 500):
            chunk = items[i:i + 500]
            for r in _q(repo, "SELECT character_id, location, item_id, quantity, observed_at FROM inventory_snapshot "
                              f"WHERE item_id IN ({','.join('?' * len(chunk))})", chunk):
                self.qty[(r["character_id"], r["location"], r["observed_at"], r["item_id"])] = int(r["quantity"])

    def held(self, item_id: int, t: int | None = None) -> tuple[int | None, int]:
        """(time of the newest snapshot used, units held), (None, 0) when there is no snapshot."""
        newest, total = None, 0
        for (cid, loc), ts in self.times.items():
            k = len(ts) if t is None else bisect_right(ts, t)
            if not k:
                continue
            at = ts[k - 1]
            newest = at if newest is None else max(newest, at)
            total += self.qty.get((cid, loc, at, item_id), 0)
        return newest, total


def _load(repo) -> dict:
    sessions = {}
    for s in _q(repo, "SELECT session_id, character_id, started_at, ended_at, consumables_cost, zone, notes "
                      "FROM farming_session WHERE ended_at IS NOT NULL"):
        sessions[s["session_id"]] = s
    if not sessions:                    # a caller that only answers the GI-096 statement
        for s in _q(repo, "SELECT session_id, started_at, ended_at, consumables_cost, notes FROM farming_session "
                          "WHERE ended_at IS NOT NULL AND ended_at > started_at"):
            sessions[s["session_id"]] = s
    loot: dict[int, list[tuple[int, int]]] = defaultdict(list)       # item -> [(session, qty)]
    for r in _q(repo, "SELECT i.session_id, i.item_id, i.quantity FROM farming_session_item i "
                      "JOIN farming_session s USING (session_id) WHERE s.ended_at IS NOT NULL AND i.quantity > 0"):
        if r["session_id"] in sessions:
            loot[r["item_id"]].append((r["session_id"], int(r["quantity"])))
    items = list(loot)
    mails: dict[int, list] = defaultdict(list)
    for i in range(0, len(items), 500):
        chunk = items[i:i + 500]
        marks = ",".join("?" * len(chunk))
        rows = _q(repo, "SELECT mail_id, character_id, kind, item_id, occurred_at, quantity, gross, cut, net, deposit "
                        f"FROM auction_mail WHERE item_id IN ({marks}) ORDER BY occurred_at, mail_id", chunk)
        if not rows:                    # the GI-096 statements (kept so older callers and doubles still answer)
            rows = [{**dict(r), "kind": "purchase"} for r in _q(
                repo, "SELECT item_id, occurred_at, quantity FROM auction_mail WHERE kind='purchase' "
                      f"AND item_id IN ({marks})", chunk)]
            rows += [{**dict(r), "kind": "sale"} for r in _q(
                repo, "SELECT item_id, occurred_at, quantity, gross, cut, net, deposit FROM auction_mail WHERE "
                      f"kind='sale' AND item_id IN ({marks}) ORDER BY occurred_at", chunk)]
        for r in rows:
            mails[r["item_id"]].append(r)
    # crafts: reagents used, outputs made
    crafts = _q(repo, "SELECT character_id, recipe_id, crafts, occurred_at FROM craft_log")
    reagents: dict[int, list] = defaultdict(list)
    outputs: dict[int, list] = defaultdict(list)
    if crafts:
        for r in _q(repo, "SELECT recipe_id, item_id, quantity FROM recipe_reagent"):
            reagents[r["recipe_id"]].append((r["item_id"], int(r["quantity"])))
        for r in _q(repo, "SELECT recipe_id, item_id, qty_min, qty_max, qty_expected FROM recipe_output"):
            exp = r["qty_expected"] if r["qty_expected"] is not None else (r["qty_min"] + r["qty_max"]) / 2
            outputs[r["recipe_id"]].append((r["item_id"], float(exp)))
    des = _q(repo, "SELECT character_id, item_id, occurred_at FROM de_event WHERE item_id IS NOT NULL")
    vendor = _q(repo, "SELECT tx_id, character_id, occurred_at, amount FROM gold_transaction WHERE "
                      "category='vendor_sale' AND duplicate_of IS NULL AND amount > 0 ORDER BY occurred_at")
    any_sale_mail = bool(_q(repo, "SELECT 1 x FROM auction_mail WHERE kind='sale' LIMIT 1")) or \
        any(m["kind"] == "sale" for ms in mails.values() for m in ms)
    vendor_price: dict[int, int | None] = {}
    try:
        info = repo.items(items) if items else {}
        vendor_price = {i: (info.get(i) or {}).get("vendor_sell") for i in items}
    except Exception:  # noqa: BLE001 - no item catalogue: vendor prices unknown
        vendor_price = {}
    return {"sessions": sessions, "loot": loot, "mails": mails, "crafts": crafts, "reagents": reagents,
            "outputs": outputs, "des": des, "vendor": vendor, "any_sale_mail": any_sale_mail,
            "vendor_price": vendor_price, "inventory": _Inventory(repo, items)}


def _coin(notes) -> int:
    try:
        return int((json.loads(notes or "{}") or {}).get("lootCopper", 0) or 0)
    except (ValueError, TypeError, AttributeError):
        return 0


def attribute(repo, *, max_age_days: int = MAX_SALE_AGE_DAYS, unit_values: dict[int, int] | None = None) -> dict:
    """Attribute realised revenue to farming sessions.

    unit_values: {item_id: copper per unit} to weigh the confidence by value (the service passes today's
    market value, else the vendor price); without it (or when an item of the session has none) the
    session's shares are by units, and say so.

    -> {"sessions": {session_id: summary}, "allocations": [attributed sale...],
        "unattributed_sales": [sold units no known lot explains], "assumptions": [...]}"""
    d = _load(repo)
    sessions, inv = d["sessions"], d["inventory"]
    max_age = max_age_days * DAY_MS
    out: dict[int, dict] = {}
    for sid, s in sessions.items():
        start, end = s["started_at"], s["ended_at"]
        hours = (end - start) / HOUR_MS if end is not None and start is not None and end > start else None
        out[sid] = {
            "session_id": sid, "character_id": _get(s, "character_id"), "zone": _get(s, "zone"),
            "hours": hours, "coin": _coin(_get(s, "notes")), "consumables": int(_get(s, "consumables_cost", 0) or 0),
            "units_looted": 0, "units_sold": 0, "units_sold_no_amount": 0, "ah_sales": 0, "last_sale_at": None,
            "units_crafted": 0, "units_disenchanted": 0, "unsold_units": 0, "unknown_units": 0,
            "units_sold_by_other_character": 0, "vendor_sales": 0, "vendor_sales_unattributed": 0,
            "rules": {}, "items": {}, "_w": 0.0}
    allocations: list[dict] = []
    unattributed: list[dict] = []
    own_price: dict[int, dict] = {}          # item -> your own sale price and listing sell-through

    def item_row(sid: int, iid: int) -> dict:
        return out[sid]["items"].setdefault(iid, {"item_id": iid, "looted": 0, "sold": 0, "proceeds": 0,
                                                  "crafted": 0, "disenchanted": 0, "unsold": 0, "unknown": 0})

    # crafts and disenchants per item
    used: dict[int, list] = defaultdict(list)       # item -> [(t, units, character, why)]
    made: dict[int, list] = defaultdict(list)       # item -> [(t, units, character)]
    for c in d["crafts"]:
        n = int(c["crafts"] or 0)
        for iid, q in d["reagents"].get(c["recipe_id"], ()):
            used[iid].append((c["occurred_at"], q * n, c["character_id"], "crafted"))
        for iid, q in d["outputs"].get(c["recipe_id"], ()):
            if round(q * n) > 0:
                made[iid].append((c["occurred_at"], round(q * n), c["character_id"]))
    for e in d["des"]:
        used[e["item_id"]].append((e["occurred_at"], 1, e["character_id"], "disenchanted"))

    for iid, sess_lots in d["loot"].items():
        events: list[tuple] = []                       # (time, order, kind, payload)
        checked: set[int] = set()
        for sid, qty in sess_lots:
            s = sessions[sid]
            out[sid]["units_looted"] += qty
            item_row(sid, iid)["looted"] += qty
            lot = {"t": s["started_at"], "age_from": s["ended_at"] or s["started_at"], "left": qty, "origin": "farm",
                   "session_id": sid, "char": _get(s, "character_id")}
            events.append((lot["t"], 1, "lot", lot))
            at, held = inv.held(iid, s["started_at"])
            if at is not None and at not in checked:    # what was already there before the session
                checked.add(at)
                events.append((at, 0, "prior", held))
        returned = sold_units = 0
        prices: list[float] = []
        for m in d["mails"].get(iid, ()):
            qty = int(_get(m, "quantity", 0) or 0)
            if m["kind"] == "purchase":
                if qty > 0:
                    events.append((m["occurred_at"], 1, "lot", {
                        "t": m["occurred_at"], "age_from": m["occurred_at"], "left": qty, "origin": "bought",
                        "session_id": None, "char": _get(m, "character_id")}))
            elif m["kind"] == "sale":
                events.append((m["occurred_at"], 3, "sale", m))
                net = _sale_net(m)
                if qty > 0:
                    sold_units += qty
                    if net is not None:
                        prices.append(net / qty)
            elif m["kind"] == "expired":
                returned += max(0, qty)                 # a return changes nothing: the units are still yours
        own_price[iid] = {"sales": len(prices), "unit": round(median(prices)) if prices else None,
                          "listing_sell_through": round(sold_units / (sold_units + returned), 3)
                          if sold_units + returned else None, "units_expired": returned}
        for t, n, cid in made.get(iid, ()):
            events.append((t, 1, "lot", {"t": t, "age_from": t, "left": n, "origin": "crafted", "session_id": None,
                                         "char": cid}))
        for t, n, cid, why in used.get(iid, ()):
            events.append((t, 2, "use", (n, cid, why)))
        events.sort(key=lambda e: (e[0], e[1]))
        active: list[dict] = []

        def ordered(lots: list[dict], cid) -> list[dict]:
            """The seller's own lots (or lots/mail with no character) oldest first, then other characters'."""
            mine = [x for x in lots if x["char"] is None or cid is None or x["char"] == cid]
            other = [x for x in lots if not (x["char"] is None or cid is None or x["char"] == cid)]
            return sorted(mine, key=lambda x: x["t"]) + sorted(other, key=lambda x: x["t"])

        for t, _, kind, p in events:
            if kind == "lot":
                active.append(p)
            elif kind == "prior":
                known = sum(x["left"] for x in active)
                if p > known:                           # held more than your records explain: older stock
                    active.append({"t": t, "age_from": t, "left": p - known, "origin": "prior",
                                   "session_id": None, "char": None})
            elif kind == "use":
                want, cid, why = p
                for lot in ordered([x for x in active if x["left"] > 0], cid):
                    if want <= 0:
                        break
                    take = min(want, lot["left"])
                    lot["left"] -= take
                    want -= take
                    if lot["origin"] == "farm":
                        key = "units_crafted" if why == "crafted" else "units_disenchanted"
                        out[lot["session_id"]][key] += take
                        item_row(lot["session_id"], iid)[why] += take
            else:
                want = int(_get(p, "quantity", 0) or 0)
                if want <= 0:
                    continue
                qty, net, seller = want, _sale_net(p), _get(p, "character_id")
                open_lots = [x for x in active if x["left"] > 0 and t - x["age_from"] <= max_age]
                only = len(open_lots) == 1
                for lot in ordered(open_lots, seller):
                    if want <= 0:
                        break
                    take = min(want, lot["left"])
                    lot["left"] -= take
                    want -= take
                    if lot["origin"] != "farm":
                        continue                        # bought, crafted or older stock: not farming income
                    sid = lot["session_id"]
                    o = out[sid]
                    who = ("character_unknown" if lot["char"] is None or seller is None
                           else "same_character" if lot["char"] == seller else "other_character")
                    rule = ("only_lot_" if only else "fifo_") + who
                    # the sale's proceeds split by units, rounded down (never more than was received)
                    got = None if net is None else net * take // qty
                    o["units_sold"] += take
                    o["rules"][rule] = o["rules"].get(rule, 0) + take
                    o["_w"] += RULES[rule][0] * take
                    if who == "other_character":
                        o["units_sold_by_other_character"] += take
                    row = item_row(sid, iid)
                    row["sold"] += take
                    if got is None:
                        o["units_sold_no_amount"] += take
                    else:
                        o["ah_sales"] += got
                        row["proceeds"] += got
                    o["last_sale_at"] = max(o["last_sale_at"] or 0, t)
                    mid = _get(p, "mail_id")
                    allocations.append({
                        "session_id": sid, "item_id": iid, "units": take, "proceeds": got,
                        "source": f"auction_mail:{mid}" if mid is not None else "auction_mail",
                        "mail_id": mid, "sold_at": t, "seller_character_id": seller,
                        "farmer_character_id": lot["char"], "rule": rule, "rule_weight": RULES[rule][0],
                        "open_lots": len(open_lots), "sale_units": qty,
                        "during_session": t < lot["age_from"]})
                if want > 0:
                    unattributed.append({"item_id": iid, "units": want, "mail_id": _get(p, "mail_id"), "sold_at": t,
                                         "reason": "no known units of this item were open before this sale "
                                                   f"(or they were older than {max_age_days} days)"})
        # what's left: still held (inventory recorded after the session), or gone without a record
        at, held = inv.held(iid)
        for lot in sorted((x for x in active if x["left"] > 0), key=lambda x: -x["t"]):   # newest units stay longest
            have = 0
            if at is not None and at >= lot["age_from"]:
                have = min(lot["left"], held)
                held -= have
            if lot["origin"] == "farm":
                o, row = out[lot["session_id"]], item_row(lot["session_id"], iid)
                o["unsold_units"] += have
                o["unknown_units"] += lot["left"] - have
                row["unsold"] += have
                row["unknown"] += lot["left"] - have

    _vendor(d, out)
    values = unit_values or {}
    for o in out.values():
        _finish(o, values, own_price, d["any_sale_mail"])
    return {"sessions": out, "allocations": allocations, "unattributed_sales": unattributed,
            "assumptions": assumptions(max_age_days), "rules": {k: {"weight": w, "meaning": m}
                                                                 for k, (w, m) in RULES.items()}}


def _vendor(d: dict, out: dict[int, dict]) -> None:
    """Vendor money the farming character took DURING a session, up to the vendor value of the session's
    units whose fate is otherwise unrecorded (vendor sales are a total per visit, not itemised)."""
    by_char: dict[int, list] = defaultdict(list)
    for v in d["vendor"]:
        by_char[v["character_id"]].append(v)
    for sid, o in out.items():
        s = d["sessions"][sid]
        cid = o["character_id"]
        o["vendor_tx"] = []
        if cid is None or s["ended_at"] is None:
            continue
        txs = [v for v in by_char.get(cid, ()) if s["started_at"] <= v["occurred_at"] <= s["ended_at"]]
        if not txs:
            continue
        total = sum(v["amount"] for v in txs)
        cap, unpriced = 0, 0
        for row in o["items"].values():
            vp = d["vendor_price"].get(row["item_id"])
            if vp is None:
                unpriced += 1 if row["unknown"] else 0
            else:
                cap += vp * row["unknown"]
        o["vendor_sales"] = min(total, cap)
        o["vendor_sales_unattributed"] = total - o["vendor_sales"]
        o["vendor_cap"] = cap
        o["vendor_items_without_price"] = unpriced
        o["vendor_tx"] = [{"source": f"gold_transaction:{v['tx_id']}", "tx_id": v["tx_id"], "at": v["occurred_at"],
                           "amount": v["amount"], "rule": VENDOR_RULE} for v in txs]


def _finish(o: dict, values: dict[int, int], own_price: dict[int, dict], any_sale_mail: bool) -> None:
    rows = list(o["items"].values())
    looted = o["units_looted"]
    by_value = bool(rows) and all(values.get(r["item_id"]) for r in rows)

    def share(key_units) -> float | None:
        if not looted:
            return None
        if by_value:
            tot = sum(values[r["item_id"]] * r["looted"] for r in rows)
            return round(sum(values[r["item_id"]] * key_units(r) for r in rows) / tot, 3) if tot else None
        return round(sum(key_units(r) for r in rows) / looted, 3)

    o["share_basis"] = "loot value" if by_value else "looted units"
    o["matched_value_share"] = share(lambda r: r["sold"])
    o["known_fate_share"] = share(lambda r: r["sold"] + r["crafted"] + r["disenchanted"] + r["unsold"])
    quality = round(o.pop("_w") / o["units_sold"], 3) if o["units_sold"] else None
    o["allocation_quality"] = quality
    if not looted:
        conf = 1.0                                     # nothing to match: the coin was observed
    else:
        conf = round((o["known_fate_share"] or 0.0) * (quality if quality is not None else 1.0), 3)
    o["confidence"] = conf
    o["confidence_label"] = "high" if conf >= CONFIDENCE_HIGH else "medium" if conf >= CONFIDENCE_MEDIUM else "low"
    o["sold_share"] = round(o["units_sold"] / looted, 3) if looted else None
    o["consumables_recorded"] = o["consumables"] > 0
    o["realised_revenue"] = o["coin"] + o["ah_sales"] + o["vendor_sales"]
    o["realized_total"] = o["realised_revenue"] - o["consumables"]
    hours = o["hours"]
    o["realized_gph"] = round(o["realized_total"] / hours) if hours else None
    o["gph_reason"] = None if hours else "the session has no duration (start and end time are the same or missing)"
    o["hours"] = round(hours, 3) if hours else hours
    pct = round(100 * (o["matched_value_share"] or 0))
    if not hours:
        o["realised_status"], o["gph_realised_so_far"] = "no_hours", None
        o["realised_note"] = o["gph_reason"]
    elif o["confidence_label"] == "low":
        o["gph_realised_so_far"] = None
        if not any_sale_mail:
            o["realised_status"] = "no_data"
            o["realised_note"] = "no sales data: no auction sale mail has been recorded, so only the estimate is shown"
        else:
            o["realised_status"] = "insufficient"
            o["realised_note"] = f"not enough matched sales yet ({pct}% of {o['share_basis']} matched)"
    else:
        o["realised_status"], o["gph_realised_so_far"] = "ok", o["realized_gph"]
        o["realised_note"] = None
    # projection: only the units confirmed still held, at your own price and your own listing sell-through
    o["gph_realised_projected"], o["projected_value"] = None, None
    held = [r for r in rows if r["unsold"]]
    if o["gph_realised_so_far"] is None:
        o["projected_reason"] = "not projected: " + (o["realised_note"] or "no realised figure")
    elif not held:
        o["projected_reason"] = "not projected: no units of this session are confirmed still in your inventory"
    else:
        thin = [r["item_id"] for r in held if (own_price.get(r["item_id"]) or {}).get("sales", 0) < MIN_OWN_SALES
                or (own_price[r["item_id"]]).get("listing_sell_through") is None]
        if thin:
            o["projected_reason"] = (f"not projected: fewer than {MIN_OWN_SALES} of your own sales for {len(thin)} "
                                     "unsold item type(s), so there is no own price to value them at")
        else:
            extra = sum(round(r["unsold"] * own_price[r["item_id"]]["unit"] * own_price[r["item_id"]]["listing_sell_through"])
                        for r in held)
            o["projected_value"] = extra
            o["gph_realised_projected"] = round((o["realized_total"] + extra) / hours)
            o["projected_reason"] = None
    o["items"] = sorted(rows, key=lambda r: -r["looted"])


def assumptions(max_age_days: int = MAX_SALE_AGE_DAYS) -> list[str]:
    return [
        "a session's loot is recorded per item for the whole session (no time per drop, no item variant): its units "
        "count as yours from the session's start",
        f"a sale is matched to loot at most {max_age_days} days old (an assumption, the Flip Tracker's look-back), "
        "oldest units first, the selling character's own units before another character's",
        "units you bought on the AH, crafted, or already held before the session (when your inventory was recorded) "
        "are separate lots: selling them is not farming income",
        "mail between your characters is not recorded: a sale by another character is a transfer inferred from the "
        "item and the time, and lowers the confidence",
        "farmed materials used in your crafts or disenchanted count as accounted for, not as income: the crafted "
        "item's sale belongs to the Craft Tracker",
        "vendor sales are totals per visit, not per item: only vendor money the farming character took during the "
        "session counts, up to the vendor value of that session's unaccounted units",
        "unsold = still in your recorded inventory after the session; unknown = no record of what happened to it",
        "consumables count only when recorded on the session (the addon does not record them yet)",
    ]
