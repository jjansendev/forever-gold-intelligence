"""What your characters hold is worth: item names, a value per stack and a net worth per character and
account-wide (gold + stock).

Valuation basis (GB-027): the item's AH sell quote at the house (market/quote.TrustModel.sell_price): the live
market value, outlier-guarded (a live value 5x or more over the 30-day median is valued at the median, so one
lone high listing can't inflate net worth); when not live, the lower of the 30-day median (5+ days in its window)
and the last price seen; else what a vendor pays. An item with none of those is "unpriced":
it is listed, counted separately and never valued at 0. Values are what the stock would fetch before
the AH cut and deposit, so they are an estimate of worth, not of what selling it all would bring."""
from __future__ import annotations


BASIS = {"ah_now": "AH market value now", "ah_median": "AH 30-day median", "ah_last_seen": "AH last price seen",
         "vendor": "vendor sell price"}
QUOTE_BASIS = {"live": "ah_now", "median": "ah_median", "last_seen": "ah_last_seen"}


def item_value(svc, market_id: str | None, item_id: int, vendor_sell: int | None, now: int,
               tms: dict | None = None) -> dict:
    if market_id:
        from .market.quote import TrustModel
        tms = {} if tms is None else tms
        tm = tms.get(market_id) or tms.setdefault(market_id, TrustModel(svc.repo, svc.h, market_id, now))
        q = tm.sell_price(str(item_id))
        if q.value:
            # the quote is dated by the observation it rests on (the median: its newest raw observation, GI-002)
            return {"unit": int(q.value), "basis": QUOTE_BASIS.get(q.basis, "ah_median"),
                    "observed_at": q.observed_at, "days": q.days}
    if vendor_sell:
        return {"unit": int(vendor_sell), "basis": "vendor", "observed_at": None}
    return {"unit": None, "basis": None, "observed_at": None}


TRUST_BASIS = {"ah_now": "live", "ah_median": "median", "ah_last_seen": "last_seen", "vendor": "vendor"}


def _trust(svc, tms: dict, market_id: str | None, item_id: int, v: dict, now: int) -> dict:
    """The row's trust fields (conf, age, basis, flags): the AH value's confidence from the shared trust
    model (market/quote.py), dated by the observation the value rests on; a vendor price is fixed."""
    if v["basis"] is None:
        return {"conf": 0.0, "age": None, "trust_basis": "none", "trust_flags": ["no_price"]}
    if v["basis"] == "vendor" or not market_id:
        return {"conf": 0.95, "age": None, "trust_basis": "vendor", "trust_flags": []}
    from .market.quote import TrustModel
    tm = tms.setdefault(market_id, TrustModel(svc.repo, svc.h, market_id, now))
    q = tm.sell_price(str(item_id))
    flags = [f for f in q.flags if f != "lone_high"]
    if v["basis"] in ("ah_median", "ah_last_seen") and "stale" not in flags:
        flags.append("stale")
    return {"conf": q.confidence, "age": None if not v["observed_at"] else max(0, (now - v["observed_at"]) // 1000),
            "trust_basis": TRUST_BASIS[v["basis"]], "trust_flags": flags, "days": v.get("days") or q.days}


def _active_auction_units(repo, now: int) -> dict[tuple[int, int], int]:
    """Units still listed per (character, item) by the My Auctions rule (GB-170); 0 = every auction of it ended."""
    from .alerts import auction_ends
    out: dict[tuple[int, int], int] = {}
    for r in repo.query("SELECT character_id, item_id, quantity, seen_at, time_left_s FROM own_auction WHERE status<>1"):
        k = (r["character_id"], r["item_id"])
        live = now <= auction_ends(r["seen_at"], r["time_left_s"])
        out[k] = out.get(k, 0) + (max(1, r["quantity"]) if live else 0)
    return out


def _ended_units(active: dict, cid: int | None, r: dict, now: int) -> int:
    """Units of an inventory row that were in auctions which have since ended: sold, or back in the mail or
    bags, so counting them again would double them (SPEC-1 amendment 1)."""
    if r.get("location") != "auctions":
        return 0
    k = (cid, r["item_id"])
    if k in active:
        return max(0, r["quantity"] - active[k])
    from .alerts import auction_ends             # no auction rows (an older addon): by the record's age
    return r["quantity"] if now > auction_ends(r.get("observed_at"), None) else 0


def add_worth(svc, chars: list[dict], market_id: str | None) -> dict:
    """Adds names and values to each character's inventory rows, and per-character totals. Returns the
    account totals."""
    now = svc.clock()
    ids = {r["item_id"] for c in chars for r in c.get("inventory") or []}
    names = svc.names({str(i) for i in ids}) if ids else {}
    info = {i: dict(v) for i, v in (svc.repo.items(ids) if ids else {}).items()}
    missing = [i for i in ids if not (info.get(i) or {}).get("vendor_sell") or (info.get(i) or {}).get("quality") is None]
    for j in range(0, len(missing), 500):        # Forever's own item data (recipe database download)
        chunk = missing[j:j + 500]
        for r in svc.repo.query(f"SELECT item_id, sell, quality FROM catalog_item WHERE item_id IN "
                                f"({','.join('?' * len(chunk))})", chunk):
            e = info.setdefault(r["item_id"], {})
            if not e.get("vendor_sell") and r["sell"]:
                e["vendor_sell"] = r["sell"]
            if e.get("quality") is None:
                e["quality"] = r["quality"]
    memo: dict[tuple[str | None, int], dict] = {}
    tms: dict = {}                               # market -> TrustModel (trust fields per row, P3-03)
    acct = {"gold": 0, "gold_known": 0, "stock_value": 0, "unpriced_types": 0, "net_worth": 0, "by_basis": {}}
    seen_unpriced: set[int] = set()
    # SPEC-1 C2/C3: when each character's bags and bank were last proven read (inventory.read, or newer rows)
    read = svc.repo.get_setting("inventory.read")
    read = read if isinstance(read, dict) else {}
    unread = {"bags": 0, "bank": 0}
    active = _active_auction_units(svc.repo, now)
    oldest: dict | None = None
    ended_total = 0
    for c in chars:
        home = c.get("home_market_id")
        mk = home if home and svc.repo.get_market(home) else market_id
        stock, unpriced, ended, held_any = 0, 0, 0, False
        by_basis: dict = {}
        for r in c.get("inventory") or []:
            iid = r["item_id"]
            r["name"] = names.get(str(iid))
            r["quality"] = (info.get(iid) or {}).get("quality")
            k = (mk, iid)
            if k not in memo:
                memo[k] = item_value(svc, mk, iid, (info.get(iid) or {}).get("vendor_sell"), now, tms)
            v = memo[k]
            r["unit_value"], r["basis"], r["price_observed_at"] = v["unit"], v["basis"], v["observed_at"]
            r.update(_trust(svc, tms, mk, iid, v, now))
            gone = _ended_units(active, c.get("character_id"), r, now)
            if gone:
                r["ended_quantity"] = gone
                ended += gone
            held = r["quantity"] - gone
            r["value"] = v["unit"] * held if v["unit"] is not None and held else None
            if not held:
                continue                          # nothing of it left to value: ended, not unpriced
            held_any = True
            if r["value"] is None:
                unpriced += 1
                seen_unpriced.add(iid)
            else:
                stock += r["value"]
                by_basis[v["basis"]] = by_basis.get(v["basis"], 0) + r["value"]
        gold = c.get("gold")
        locations = {}
        for loc in ("bags", "bank"):
            stamps = [r["observed_at"] for r in c.get("inventory") or [] if r.get("location") == loc
                      and isinstance(r.get("observed_at"), int)]
            rd = read.get(f"{c.get('character_id')}:{loc}")
            if isinstance(rd, int) and not isinstance(rd, bool) and rd > 0:
                stamps.append(rd)
            locations[loc] = {"read_at": max(stamps) if stamps else None}
            if not stamps:
                unread[loc] += 1
            elif oldest is None or max(stamps) < oldest["read_at"]:
                oldest = {"location": loc, "read_at": max(stamps), "character": c.get("name")}
        ended_total += ended
        gaps = [x for x in ("gold not yet read" if gold is None else "",
                            f"{unpriced} item row(s) unpriced" if unpriced else "",
                            "bags never read" if locations["bags"]["read_at"] is None else "",
                            "bank never read" if locations["bank"]["read_at"] is None else "",
                            f"{ended} auctioned item(s) ended since last seen (open the AH Auctions tab to update)" if ended else "") if x]
        c["worth"] = {"locations": locations, "net_worth_complete": not gaps,
                      "net_worth_basis": "not counted: " + "; ".join(gaps) if gaps else "gold, bags and bank read, priced stock",
                      "market_id": mk, "stock_value": stock, "unpriced_rows": unpriced, "by_basis": by_basis,
                      "gold": gold, "gold_known": gold is not None,
                      # nothing known (no gold snapshot, nothing held): unknown, not 0
                      "net_worth": None if gold is None and not held_any else (gold or 0) + stock}
        acct["stock_value"] += stock
        acct["gold"] += gold or 0
        acct["gold_known"] += 1 if gold is not None else 0
        for b, x in by_basis.items():
            acct["by_basis"][b] = acct["by_basis"].get(b, 0) + x
    acct["unpriced_types"] = len(seen_unpriced)
    acct["net_worth"] = acct["gold"] + acct["stock_value"]
    # a character whose gold was never read adds nothing to the sum: that is unknown, not 0. Say how many, and
    # that the total is then incomplete (GF-13); unpriced stock likewise.
    gold_unknown = sum(1 for c in chars if c.get("gold") is None)
    acct["gold_unknown"] = gold_unknown
    acct["bags_unread"], acct["bank_unread"] = unread["bags"], unread["bank"]
    acct["ended_auction_items"] = ended_total
    acct["oldest_read"] = oldest                  # the oldest bags/bank record in the total, None = none read
    acct["net_worth_complete"] = (gold_unknown == 0 and not seen_unpriced and not any(unread.values())
                                  and not ended_total)
    acct["net_worth_basis"] = ("gold, bags and bank read on every character plus priced stock" if acct["net_worth_complete"] else
                               "not counted: " + "; ".join(x for x in (
                                   f"gold not yet read on {gold_unknown} character(s)" if gold_unknown else "",
                                   f"{len(seen_unpriced)} item type(s) unpriced" if seen_unpriced else "",
                                   f"bags never read on {unread['bags']} character(s)" if unread["bags"] else "",
                                   f"bank never read on {unread['bank']} character(s)" if unread["bank"] else "",
                                   f"{ended_total} auctioned item(s) ended since last seen (open the AH Auctions tab to update)" if ended_total else "") if x))
    acct["characters"] = len(chars)
    acct["market_id"] = market_id
    acct["basis_labels"] = BASIS
    acct["note"] = ("Stock is valued at the AH sell price: the market value now where the price is live (a lone listing "
                    "5x over the 30-day median counts at the median), else the lower of the 30-day median and the "
                    "last price seen at that house, else the vendor price; items with none of these are unpriced "
                    "(not counted as 0). "
                    "Before the AH cut and deposit: an estimate of worth, not of what selling it all would bring. "
                    "It can be too high: auctions that sold since you last opened the AH, and soulbound items, "
                    "which the app can't tell apart yet, are still counted.")
    return acct
