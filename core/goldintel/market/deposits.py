"""AH deposits learned in game (addon 0.10.8+).

The addon asks the client what a posting would cost (C_AuctionHouse.CalculateItemDeposit /
CalculateCommodityDeposit, feature-detected: nothing is recorded on a client without them) for the
stacks in your bags when you open the AH, and again when you post; it also records what your gold
actually dropped by right after a post ("paid"). Saved as GoldIntelDB.deposits:
    ["itemID:quantity:duration:house"] = "deposit,source,time"     duration 1/2/3 = 12/24/48 h

Here they become per-unit deposits per house and duration. Deposits scale with the stack (Classic
rule: a share of the vendor price per unit), so a per-unit value from the largest observed stack is
scaled to the quantity asked for and labelled as learned. Nothing is guessed when there's no
observation: callers keep their "deposit excluded" caveat.
"""
from __future__ import annotations

import math

DURATION_H = {1: 12, 2: 24, 3: 48}
SOURCES = ("paid", "post", "quote")          # preference: what you were charged, then the client's quotes

SCHEMA = """CREATE TABLE IF NOT EXISTS auction_deposit (
    market_id   TEXT NOT NULL,
    item_id     INTEGER NOT NULL,
    quantity    INTEGER NOT NULL,
    duration_h  INTEGER NOT NULL,
    deposit     INTEGER NOT NULL,          -- copper for the whole posting
    source      TEXT NOT NULL,             -- paid | post | quote
    observed_at INTEGER NOT NULL,          -- ms
    PRIMARY KEY (market_id, item_id, quantity, duration_h, source))"""


def ensure(repo) -> None:
    repo.conn.execute(SCHEMA)


def import_saved(repo, deposits, market_for) -> int:
    """GoldIntelDB.deposits -> auction_deposit. market_for(house) -> market id or None. Returns rows."""
    if not isinstance(deposits, dict):
        return 0
    ensure(repo)
    n = 0
    for key, val in deposits.items():
        try:
            item, qty, dur, house = str(key).split(":", 3)
            dep, src, t = str(val).split(",", 2)
            item, qty, dur, dep, t = int(item), int(qty), int(dur), int(dep), float(t)
        except (TypeError, ValueError):
            continue
        market = market_for(house)
        if not market or dur not in DURATION_H or qty <= 0 or dep < 0 or src not in SOURCES:
            continue
        repo.conn.execute(
            "INSERT INTO auction_deposit VALUES (?,?,?,?,?,?,?) ON CONFLICT(market_id, item_id, quantity, duration_h, source) "
            "DO UPDATE SET deposit=excluded.deposit, observed_at=excluded.observed_at WHERE excluded.observed_at >= observed_at",
            (market, item, qty, DURATION_H[dur], dep, src, int(t * 1000)))
        n += 1
    return n


def learned(repo, market_id: str, item_ids=None) -> dict:
    """{item_id: {duration_h: {"per_unit": float, "quantity": q, "deposit": d, "source": s, "observed_at": t}}}
    from the best observation per item and duration (paid > post > quote, then the largest stack)."""
    try:
        rows = repo.query("SELECT * FROM auction_deposit WHERE market_id=?", (market_id,))
    except Exception:  # noqa: BLE001 - table not created yet: nothing learned
        return {}
    want = set(item_ids) if item_ids is not None else None
    out: dict = {}
    for r in rows:
        if want is not None and r["item_id"] not in want:
            continue
        rank = (SOURCES.index(r["source"]) if r["source"] in SOURCES else 9, -r["quantity"], -r["observed_at"])
        cur = out.setdefault(r["item_id"], {}).get(r["duration_h"])
        if cur is None or rank < cur["_rank"]:
            out[r["item_id"]][r["duration_h"]] = {"per_unit": r["deposit"] / r["quantity"], "quantity": r["quantity"],
                                                  "deposit": r["deposit"], "source": r["source"],
                                                  "observed_at": r["observed_at"], "_rank": rank}
    for d in out.values():
        for v in d.values():
            v.pop("_rank", None)
    return out


def deposit_for(learn: dict, item_id: int, quantity: int, duration_h: int = 24) -> int | None:
    """Deposit for posting `quantity` of the item for `duration_h`, from what was learned; None if not."""
    obs = (learn.get(item_id) or {}).get(duration_h)
    if not obs or quantity <= 0:
        return None
    if quantity == obs["quantity"]:
        return obs["deposit"]
    return math.ceil(obs["per_unit"] * quantity)


def note(learn: dict, item_id: int, quantity: int, duration_h: int = 24, fmt=None) -> str | None:
    """The caveat line that replaces 'deposit excluded' when the deposit has been learned."""
    d = deposit_for(learn, item_id, quantity, duration_h)
    if d is None:
        return None
    obs = learn[item_id][duration_h]
    how = {"paid": "charged in game", "post": "quoted by the game when you posted",
           "quote": "quoted by the game at the AH"}.get(obs["source"], obs["source"])
    scaled = "" if quantity == obs["quantity"] else f", scaled from a stack of {obs['quantity']}"
    money = fmt(d) if fmt else f"{d}c"
    return (f"deposit {money} for {quantity} at {duration_h} h ({how}{scaled}): back when it sells, "
            f"lost if it expires; not counted in the profit")


def apply_to_opportunities(repo, opps: list[dict], *, market_key: str | None, market_id: str | None = None,
                           units_key: str = "units", fmt=None) -> int:
    """Swap the 'deposit excluded' caveat for the learned deposit on rows whose item has one, and add
    `deposit` / `deposit_source` to the row. market_key: the row field naming the market you sell at
    (else market_id for all rows). Returns how many rows got a learned deposit."""
    from ..models import split_item_key
    cache: dict = {}
    n = 0
    for o in opps:
        m = o.get(market_key) if market_key else market_id
        if not m:
            continue
        if m not in cache:
            cache[m] = learned(repo, m)
        learn = cache[m]
        if not learn:
            continue
        item = split_item_key(o["item_key"])[0]
        units = int(o.get(units_key) or 0)
        line = note(learn, item, units, 24, fmt)
        if not line:
            continue
        o["deposit"] = deposit_for(learn, item, units, 24)
        o["deposit_source"] = learn[item][24]["source"]
        o["assumptions"] = [line if a.startswith("deposit excluded") else a for a in o.get("assumptions", [])]
        if line not in o["assumptions"]:
            o["assumptions"].append(line)
        n += 1
    return n
