"""AH deposits learned in game (addon 0.10.8+).

The addon asks the client what a posting would cost (C_AuctionHouse.CalculateItemDeposit /
CalculateCommodityDeposit, feature-detected: nothing is recorded on a client without them) for the
stacks in your bags when you open the AH, and again when you post; it also records what your gold
actually dropped by right after a post ("paid"). Saved as GoldIntelDB.deposits:
    ["itemID:quantity:duration:house"] = "deposit,source,time"     duration = the client's code 1/2/3

Here they become per-unit deposits per house and duration. Deposits scale with the stack (Classic
rule: a share of the vendor price per unit), so a per-unit value from the largest observed stack is
scaled to the quantity asked for and labelled as learned. Nothing is guessed when there's no
observation: callers keep their "deposit excluded" caveat, unless the community-reported formula has
been checked against enough of these learned deposits (market/deposit_estimate.py): then the row gets
an ESTIMATED deposit, labelled as such (deposit_source "estimated").

Rows are keyed by the duration CODE the game was asked about (GI-015), with the hours that code was
believed to mean when stored (market/durations.py: assumed until the client confirms it). Older
databases keyed rows by hours under a 12/24/48 h reading; ensure() moves them to the code layout once
and keeps the old table as auction_deposit_v1 (nothing is dropped).
"""
from __future__ import annotations

import math

from . import durations as _dur

SOURCES = ("paid", "post", "quote")          # preference: what you were charged, then the client's quotes

SCHEMA = """CREATE TABLE IF NOT EXISTS auction_deposit (
    market_id     TEXT NOT NULL,
    item_id       INTEGER NOT NULL,
    quantity      INTEGER NOT NULL,
    duration_code INTEGER NOT NULL,        -- the client's duration code (1/2/3)
    duration_h    INTEGER NOT NULL,        -- hours that code was believed to mean when stored
    deposit       INTEGER NOT NULL,        -- copper for the whole posting
    source        TEXT NOT NULL,           -- paid | post | quote
    observed_at   INTEGER NOT NULL,        -- ms
    PRIMARY KEY (market_id, item_id, quantity, duration_code, source))"""


def _columns(repo, table: str) -> set[str]:
    return {r[1] for r in repo.conn.execute(f"PRAGMA table_info({table})").fetchall()}


def ensure(repo) -> None:
    """Create the table; migrate the hours-keyed layout (before GI-015) to codes, keeping the old rows
    as auction_deposit_v1. Rows whose hours aren't 12/24/48 stay only in the backup."""
    cols = _columns(repo, "auction_deposit")
    if cols and "duration_code" not in cols:
        if not _columns(repo, "auction_deposit_v1"):
            repo.conn.execute("ALTER TABLE auction_deposit RENAME TO auction_deposit_v1")
        else:                                   # a backup exists already: keep it, merge into it
            repo.conn.execute("INSERT OR IGNORE INTO auction_deposit_v1 SELECT * FROM auction_deposit")
            repo.conn.execute("DROP TABLE auction_deposit")
        repo.conn.execute(SCHEMA)
        case = " ".join(f"WHEN {h} THEN {c}" for c, h in _dur.LEGACY_HOURS.items())
        repo.conn.execute(
            f"INSERT OR IGNORE INTO auction_deposit SELECT market_id, item_id, quantity, CASE duration_h {case} END, "
            f"duration_h, deposit, source, observed_at FROM auction_deposit_v1 "
            f"WHERE duration_h IN ({','.join(str(h) for h in _dur.LEGACY_HOURS.values())})")
        return
    repo.conn.execute(SCHEMA)


def import_saved(repo, deposits, market_for) -> int:
    """GoldIntelDB.deposits -> auction_deposit. market_for(house) -> market id or None. Returns rows."""
    if not isinstance(deposits, dict):
        return 0
    ensure(repo)
    tab = _dur.table(repo)
    n = 0
    for key, val in deposits.items():
        try:
            item, qty, dur, house = str(key).split(":", 3)
            dep, src, t = str(val).split(",", 2)
            item, qty, dur, dep, t = int(item), int(qty), int(dur), int(dep), float(t)
        except (TypeError, ValueError):
            continue
        market = market_for(house)
        if not market or dur not in _dur.CODES or qty <= 0 or dep < 0 or src not in SOURCES or not math.isfinite(t):
            continue
        repo.conn.execute(
            "INSERT INTO auction_deposit VALUES (?,?,?,?,?,?,?,?) "
            "ON CONFLICT(market_id, item_id, quantity, duration_code, source) "
            "DO UPDATE SET deposit=excluded.deposit, duration_h=excluded.duration_h, observed_at=excluded.observed_at "
            "WHERE excluded.observed_at >= observed_at",
            (market, item, qty, dur, tab["hours"][dur], dep, src, int(t * 1000)))
        n += 1
    return n


def learned(repo, market_id: str, item_ids=None) -> dict:
    """{item_id: {duration_code: {"per_unit": float, "quantity": q, "deposit": d, "source": s, "observed_at": t}}}
    from the best observation per item and duration (paid > post > quote, then the largest stack)."""
    try:
        rows = repo.query("SELECT * FROM auction_deposit WHERE market_id=?", (market_id,))
    except Exception:  # noqa: BLE001 - table not created yet: nothing learned
        return {}
    legacy = {h: c for c, h in _dur.LEGACY_HOURS.items()}
    want = set(item_ids) if item_ids is not None else None
    out: dict = {}
    for r in rows:
        if want is not None and r["item_id"] not in want:
            continue
        try:
            code = r["duration_code"]
        except (IndexError, KeyError):           # old layout not migrated yet (read-only path)
            code = legacy.get(r["duration_h"])
        if code is None or not r["quantity"] or r["quantity"] <= 0:
            continue
        rank = (SOURCES.index(r["source"]) if r["source"] in SOURCES else 9, -r["quantity"], -r["observed_at"])
        cur = out.setdefault(r["item_id"], {}).get(code)
        if cur is None or rank < cur["_rank"]:
            out[r["item_id"]][code] = {"per_unit": r["deposit"] / r["quantity"], "quantity": r["quantity"],
                                       "deposit": r["deposit"], "source": r["source"],
                                       "observed_at": r["observed_at"], "_rank": rank}
    for d in out.values():
        for v in d.values():
            v.pop("_rank", None)
    return out


def deposit_for(learn: dict, item_id: int, quantity: int, duration: int = _dur.DEFAULT_CODE) -> int | None:
    """Deposit for posting `quantity` of the item with duration code `duration`, from what was learned; None if not."""
    obs = (learn.get(item_id) or {}).get(duration)
    if not obs or quantity <= 0:
        return None
    if quantity == obs["quantity"]:
        return obs["deposit"]
    return math.ceil(obs["per_unit"] * quantity)


def note(learn: dict, item_id: int, quantity: int, duration: int = _dur.DEFAULT_CODE, fmt=None,
         tab: dict | None = None) -> str | None:
    """The caveat line that replaces 'deposit excluded' when the deposit has been learned."""
    d = deposit_for(learn, item_id, quantity, duration)
    if d is None:
        return None
    obs = learn[item_id][duration]
    how = {"paid": "charged in game", "post": "quoted by the game when you posted",
           "quote": "quoted by the game at the AH"}.get(obs["source"], obs["source"])
    scaled = "" if quantity == obs["quantity"] else f", scaled from a stack of {obs['quantity']}"
    money = fmt(d) if fmt else f"{d}c"
    return (f"deposit {money} for {quantity} at {_dur.describe(duration, tab=tab or _dur.table())} ({how}{scaled}): "
            f"back when it sells, lost if it expires; not counted in the profit")


def apply_to_opportunities(repo, opps: list[dict], *, market_key: str | None, market_id: str | None = None,
                           units_key: str = "units", fmt=None) -> int:
    """Swap the 'deposit excluded' caveat for the learned deposit on rows whose item has one, and add
    `deposit` / `deposit_source` to the row. market_key: the row field naming the market you sell at
    (else market_id for all rows). The duration is the one your posting rules post the item with.
    Rows without a learned deposit get an ESTIMATED one (deposit_source "estimated", deposit_estimated True,
    deposit_basis saying what it rests on) only where the reported formula fits your learned deposits and your
    client confirmed the vendor price (deposit_estimate.py); otherwise they are left exactly as they were.
    Returns how many rows got a learned deposit (estimated ones are not counted)."""
    from ..models import split_item_key
    cache: dict = {}
    rules = tab = None
    fit: dict | None = None
    n = 0
    for o in opps:
        m = o.get(market_key) if market_key else market_id
        if not m:
            continue
        if m not in cache:
            cache[m] = learned(repo, m)
        learn = cache[m]
        if fit is None:
            fit = _usable_fit(repo)
        if not learn and not fit:
            continue
        if tab is None:
            rules, tab = _dur.load_rules(repo), _dur.table(repo)
        item = split_item_key(o["item_key"])[0]
        code = _dur.code_for_item(rules, item)
        units = int(o.get(units_key) or 0)
        line = note(learn, item, units, code, fmt, tab) if learn else None
        if not line:
            if fit:
                _apply_estimate(repo, o, m, item, units, code, tab, fit, fmt)
            continue
        o["deposit"] = deposit_for(learn, item, units, code)
        o["deposit_source"] = learn[item][code]["source"]
        o["deposit_duration"] = {"code": code, "hours": tab["hours"][code], "source": tab["source"]}
        o["assumptions"] = [line if a.startswith("deposit excluded") else a for a in o.get("assumptions", [])]
        if line not in o["assumptions"]:
            o["assumptions"].append(line)
        n += 1
    return n


def _usable_fit(repo) -> dict:
    """deposit_estimate.fit when the reported formula fits at some kind of house, else {} (no estimates)."""
    try:
        from . import deposit_estimate
        tab = _dur.table(repo)
        f = deposit_estimate.fit(repo, tab["hours"], tab["source"])
    except Exception:  # noqa: BLE001 - an estimate must never break a page
        return {}
    return f if any(h.get("verdict") == deposit_estimate.FITS for h in f["houses"].values()) else {}


def _apply_estimate(repo, o: dict, market_id: str, item: int, units: int, code: int, tab: dict, fit: dict, fmt) -> bool:
    """Put an estimated deposit (deposit_estimate.estimate) on a row that has no learned one. False: nothing known."""
    from . import deposit_estimate
    try:
        e = deposit_estimate.estimate(repo, market_id, item, units, tab["hours"][code], fit=fit)
    except Exception:  # noqa: BLE001
        return False
    if e.get("deposit") is None:
        return False
    money = fmt(e["deposit"]) if fmt else f"{e['deposit']}c"
    line = (f"deposit {money} for {units} at {_dur.describe(code, tab=tab)} ({e['label']}): "
            f"back when it sells, lost if it expires; not counted in the profit")
    o["deposit"] = e["deposit"]
    o["deposit_source"] = "estimated"
    o["deposit_estimated"] = True
    o["deposit_basis"] = e["basis"]
    o["deposit_duration"] = {"code": code, "hours": tab["hours"][code], "source": tab["source"]}
    o["assumptions"] = [line if a.startswith("deposit excluded") else a for a in o.get("assumptions", [])]
    if line not in o["assumptions"]:
        o["assumptions"].append(line)
    return True
