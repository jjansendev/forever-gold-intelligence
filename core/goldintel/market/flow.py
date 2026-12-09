"""Supply flow: what is being posted vs what is leaving, per item and house (an estimate).

Each complete Blizzard snapshot is compared, once, with the previous one of the same house and scope
(the same pairing rule as demand: at most lifecycle.MAX_GAP_MS apart). Auction ids are one global,
increasing sequence, so an id missing from the earlier snapshot is a new posting. Per item and day:

  new_units / new_auctions   posted between the two snapshots and still there
  new_low_units              of those, units priced below the earlier snapshot's cheapest
  gone_units                 whole auctions gone (bought, cancelled or expired)
  partial_units              bought out of a stack that is still listed

summary() turns a few days of that (plus demand2_daily's estimated sales) into inflow and removal
rates and flags:

  supply building   more posted than leaving (1.3x) over 2+ snapshot pairs, and listed units up 20%+
  dump              a burst of new listings below the old cheapest price (half the old supply or
                    more, in one snapshot pair), the classic undercut flood
  draining          more leaving than posted (1.3x), and listed units down 20%+

Postings bought before the next snapshot are never seen, so inflow is a lower bound (demand2 adds
an estimate of them to its sales). Every row says how many snapshot pairs and days it rests on.
"""
from __future__ import annotations

from .history import DAY_MS, epoch_day
from ..db.repository import bulk_executemany
from .lifecycle import MAX_GAP_MS

COLS = ["new_units", "new_auctions", "new_low_units", "gone_units", "partial_units", "listed_before",
        "listed_after", "pairs", "span_ms"]
BUILD_RATIO = 1.3
DUMP_SHARE = 0.5
MIN_UNITS = 5
CHANGE = 0.2


def _ref_id(ref) -> int:
    try:
        return int(str(ref).rsplit(":", 1)[-1])
    except ValueError:
        return 0


def _snapshot(repo, batch_id: int) -> dict:
    """{auction_ref: (item_key, quantity, unit_buyout)}: the demand pairing's read of the same batch (shared)."""
    from .demand import _snapshot as rows
    return {ref: v[:3] for ref, v in rows(repo, batch_id).items()}


def classify(before: dict, after: dict) -> dict[str, list[int]]:
    """{item_key: [COLS...]} for one pair (span and pairs filled by the caller)."""
    out: dict[str, list[int]] = {}
    floor: dict[str, int] = {}
    max_before = 0
    for ref, (key, qty, unit) in before.items():
        r = out.setdefault(key, [0] * len(COLS))
        r[5] += qty
        if unit and (key not in floor or unit < floor[key]):
            floor[key] = unit
        max_before = max(max_before, _ref_id(ref))
        if ref in after:
            q2 = after[ref][1]
            if q2 < qty:
                r[4] += qty - q2
        else:
            r[3] += qty
    for ref, (key, qty, unit) in after.items():
        r = out.setdefault(key, [0] * len(COLS))
        r[6] += qty
        if ref in before:
            continue
        if max_before and _ref_id(ref) and _ref_id(ref) <= max_before:
            continue                     # an old id missing from the earlier snapshot: not a new posting
        r[0] += qty
        r[1] += 1
        if unit and key in floor and unit < floor[key]:
            r[2] += qty
    return out


def record_flow(repo, batch_id: int) -> str:
    """Pair a complete Blizzard batch with its predecessor and add to supply_flow_daily (idempotent)."""
    if repo.one("SELECT 1 FROM supply_flow_batch WHERE batch_id=?", (batch_id,)):
        return "done"
    b = repo.one("SELECT batch_id, market_id, source, scope, observed_at, complete FROM ingest_batch WHERE batch_id=?",
                 (batch_id,))
    if b is None:
        return "missing"
    if b["source"] != "blizzard_api" or not b["complete"]:
        return _mark(repo, batch_id, -1, "not a complete Blizzard snapshot")
    a = repo.one("SELECT batch_id, observed_at FROM ingest_batch WHERE market_id=? AND source='blizzard_api' AND scope=? "
                 "AND complete=1 AND status='ok' AND batch_id<>? AND observed_at<? ORDER BY observed_at DESC LIMIT 1",
                 (b["market_id"], b["scope"], batch_id, b["observed_at"]))
    if a is None:
        return _mark(repo, batch_id, -1, "first snapshot")
    gap = b["observed_at"] - a["observed_at"]
    if gap <= 0 or gap > MAX_GAP_MS:
        return _mark(repo, batch_id, -1, "gap too long")
    before, after = _snapshot(repo, a["batch_id"]), _snapshot(repo, batch_id)
    if not before:
        return _mark(repo, batch_id, -1, "earlier snapshot not kept")
    rows = classify(before, after)
    day = epoch_day(b["observed_at"])
    upd = ", ".join(f"{c}={c}+excluded.{c}" for c in COLS) + ", last_listed=excluded.last_listed"
    bulk_executemany(repo, 
        f"INSERT INTO supply_flow_daily (market_id, item_key, day, {', '.join(COLS)}, first_listed, last_listed) "
        f"VALUES (?,?,?,{','.join('?' * len(COLS))},?,?) ON CONFLICT(market_id, item_key, day) DO UPDATE SET {upd}",
        [(b["market_id"], k, day, *v[:7], 1, gap, v[5], v[6]) for k, v in rows.items()])
    return _mark(repo, batch_id, a["batch_id"], "paired")


def _mark(repo, batch_id: int, prev: int, outcome: str) -> str:
    repo.conn.execute("INSERT OR REPLACE INTO supply_flow_batch VALUES (?, ?)", (batch_id, prev))
    repo.conn.commit()
    return outcome


def backfill(repo, limit: int | None = None) -> int:
    """Pair the Blizzard batches still kept that haven't been processed (oldest first)."""
    q = ("SELECT batch_id FROM ingest_batch WHERE source='blizzard_api' AND complete=1 AND batch_id NOT IN "
         "(SELECT batch_id FROM supply_flow_batch) AND EXISTS (SELECT 1 FROM auction_observation o WHERE o.batch_id=ingest_batch.batch_id) "
         "ORDER BY observed_at" + (f" LIMIT {int(limit)}" if limit else ""))
    ids = [r["batch_id"] for r in repo.query(q)]
    for i in ids:
        record_flow(repo, i)
    return len(ids)


MIN_GONE_FOR_SHARE = 5


def replaced_share(rows: list[dict]) -> float | None:
    """Of the whole auctions removed (bought, cancelled or expired), the share that new postings replaced:
    sum over days of min(new_units, gone_units) / sum of gone_units. An UPPER BOUND on the share of removals
    that were cancel-and-relist (a relist needs a new posting; a seller restocking after a sale posts one too),
    used by demand.churn_check: under 50% the removals can't mostly be relists. None with fewer than
    MIN_GONE_FOR_SHARE removed units (too few to say). Daily sums, so a posting in the morning can 'replace'
    a removal in the evening: it overstates same-hour replacement."""
    gone = sum(r["gone_units"] for r in rows)
    if gone < MIN_GONE_FOR_SHARE:
        return None
    return round(sum(min(r["new_units"], r["gone_units"]) for r in rows) / gone, 3)


def _rates(rows: list[dict], sales: dict[int, float]) -> dict:
    span_d = sum(r["span_ms"] for r in rows) / DAY_MS
    pairs = sum(r["pairs"] for r in rows)
    tot = {c: sum(r[c] for r in rows) for c in COLS}
    out_units = tot["gone_units"] + tot["partial_units"]
    sold = sum(sales.get(r["day"], 0.0) for r in rows)
    per = (lambda x: round(x / span_d, 1)) if span_d > 0 else (lambda x: None)
    last = rows[-1]
    lb = last["listed_before"] / last["pairs"] if last["pairs"] else 0
    la = last["last_listed"]                       # at the latest snapshot
    first_b = rows[0]["first_listed"]              # at the first snapshot of the window
    flags = []
    low_last = last["new_low_units"] / last["pairs"] if last["pairs"] else 0
    if (pairs >= 2 and tot["new_units"] >= MIN_UNITS and tot["new_units"] >= BUILD_RATIO * max(out_units, 1)
            and la >= (1 + CHANGE) * first_b and la - first_b >= MIN_UNITS):
        flags.append("supply building")
    if low_last >= MIN_UNITS and lb > 0 and low_last >= DUMP_SHARE * lb:
        flags.append("dump")
    if (pairs >= 2 and out_units >= MIN_UNITS and out_units >= BUILD_RATIO * max(tot["new_units"], 1)
            and la <= (1 - CHANGE) * first_b and first_b - la >= MIN_UNITS):
        flags.append("draining")
    return {"replaced_share": replaced_share(rows),
            "inflow_per_day": per(tot["new_units"]), "removed_per_day": per(out_units),
            "sold_est_per_day": per(sold) if sales else None, "net_per_day": per(tot["new_units"] - out_units),
            "new_low_per_day": per(tot["new_low_units"]), "new_auctions": tot["new_auctions"],
            "listed_first": round(first_b), "listed_now": round(la), "pairs": pairs, "days": len(rows),
            "hours": round(span_d * 24, 1), "flags": flags, "estimate": True,
            "basis": (f"{pairs} snapshot pair(s) over {span_d * 24:.0f} h ({len(rows)} day(s)); new postings bought "
                      "before the next snapshot are never seen, so inflow is a lower bound")}


def item_flow(repo, market_id: str, item_key: str, now: int, days: int = 3) -> dict | None:
    today = epoch_day(now)
    rows = repo.query(f"SELECT day, {', '.join(COLS)}, first_listed, last_listed FROM supply_flow_daily WHERE market_id=? AND item_key=? "
                      "AND day BETWEEN ? AND ? ORDER BY day", (market_id, item_key, today - days, today))
    if not rows:
        return None
    sales = _sales(repo, market_id, [item_key], today - days, today).get(item_key, {})
    out = _rates([dict(r) for r in rows], sales)
    out["daily"] = [{"day": r["day"], **{c: r[c] for c in COLS}, "sold_est": sales.get(r["day"])} for r in rows]
    return out


def _sales(repo, market_id: str, keys: list[str] | None, d0: int, d1: int) -> dict[str, dict[int, float]]:
    """Estimated units sold per item and day (demand2_daily: the source covering more of the day)."""
    out: dict[str, dict[int, tuple]] = {}
    q = "SELECT item_key, day, source, sales_est, span_ms FROM demand2_daily WHERE market_id=? AND day BETWEEN ? AND ?"
    args: tuple = (market_id, d0, d1)
    if keys is not None and len(keys) <= 300:
        q += f" AND item_key IN ({','.join('?' * len(keys))})"
        args += tuple(keys)
    try:
        rows = repo.query(q, args)
    except Exception:  # noqa: BLE001 - no demand table
        return {}
    for r in rows:
        cur = out.setdefault(r["item_key"], {}).get(r["day"])
        if cur is None or r["span_ms"] > cur[1]:
            out[r["item_key"]][r["day"]] = (r["sales_est"], r["span_ms"])
    return {k: {d: v[0] for d, v in ds.items()} for k, ds in out.items()}


def summary(repo, market_id: str, now: int, days: int = 3, flag: str | None = None, limit: int = 300,
            names: dict | None = None) -> dict:
    """Every item's inflow vs removals on a house; `flag` keeps only items with that flag."""
    today = epoch_day(now)
    by: dict[str, list[dict]] = {}
    for r in repo.query(f"SELECT item_key, day, {', '.join(COLS)}, first_listed, last_listed FROM supply_flow_daily WHERE market_id=? "
                        "AND day BETWEEN ? AND ? ORDER BY day", (market_id, today - days, today)):
        by.setdefault(r["item_key"], []).append(dict(r))
    sales = _sales(repo, market_id, None, today - days, today)
    items = []
    for k, rows in by.items():
        x = _rates(rows, sales.get(k, {}))
        if flag and flag not in x["flags"]:
            continue
        if not flag and not x["flags"] and x["listed_now"] < MIN_UNITS and (x["inflow_per_day"] or 0) < MIN_UNITS:
            continue
        x["item_key"] = k
        items.append(x)
    value = {r["item_key"]: r["market_value"] for r in repo.query(
        "SELECT item_key, market_value FROM price_daily WHERE market_id=? AND day=(SELECT MAX(day) FROM price_daily "
        "WHERE market_id=? AND day<=?) AND market_value > 0", (market_id, market_id, today))}
    for x in items:
        v = value.get(x["item_key"])
        x["market_value"] = v
        # gold a day of net supply change: ranks a 50-unit swing in a 5g item above 5,000 arrows
        x["net_gold_per_day"] = round(x["net_per_day"] * v) if (v and x["net_per_day"] is not None) else None
    items.sort(key=lambda x: (-bool(x["flags"]), -abs(x["net_gold_per_day"] or 0), -abs(x["net_per_day"] or 0)))
    counts = {f: sum(1 for x in items if f in x["flags"]) for f in ("supply building", "dump", "draining")}
    items = items[:limit]
    if names is not None:
        for x in items:
            x["name"] = names.get(x["item_key"])
    pairs = max((x["pairs"] for x in items), default=0)
    return {"market_id": market_id, "days": days, "items": items, "counts": counts, "estimate": True,
            "basis": (f"consecutive Blizzard snapshots of this house over the last {days} day(s) "
                      f"(up to {pairs} pair(s) per item)") if items else
                     "no data: needs at least two complete Blizzard snapshots of this house a few hours apart"}
