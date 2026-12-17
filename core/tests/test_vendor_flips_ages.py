"""vendor_flips reads the cheapest listing's age for the candidates that survive the filters before it, not for every
candidate (D4): the same rows, order, fields and `skipped` (counts AND order) as the one-loop version on main at 0212db1.

MAIN_VENDOR_FLIPS is that version verbatim (the method body, renamed): it is compiled in the namespace of
services/flips.py and called on the same Services object, so the two differ only in the code under test."""
from __future__ import annotations

import json
import random
import sys
import textwrap
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from goldintel import services as S  # noqa: E402
from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel.ingest.service import IngestService  # noqa: E402
from goldintel.markets import canonical_market  # noqa: E402
from goldintel.services import flips as F  # noqa: E402

import test_house_context_equivalence as HC  # noqa: E402
from test_house_context_equivalence import HORDE, NEUTRAL, DAY, HOUR, PINNED  # noqa: E402

# NOTE: the embedded method below is a FROZEN reference of vendor_flips on main 0212db1. At the next deliberate
# change to vendor_flips, delete this test module's reference (and the equivalence tests); do not update the copy.
MAIN_VENDOR_FLIPS = r'''
def main_vendor_flips(self, market_id: str, limit: int = 25, with_skipped: bool = False):
    """Unlimited vendor items that sell on the AH for more than they cost, after the cut.

    Asking prices aren't sales: anyone can list a white axe at 20g. So the sell price is what the
    item actually leaves the AH at (auctions gone early between Blizzard snapshots, median over 7
    days), never above today's market value or the 30-day median, and an item needs that evidence
    of selling, no more than 14 days of stock already listed at that pace, and is flagged when its
    cheapest listing has sat unsold for a day. Ranked by profit per day at 25% of that pace."""
    from collections import Counter
    cut = cut_rate(self.house_type(market_id))
    vend = self.repo.vendor_buy_prices()
    skipped: Counter = Counter()
    if not vend:
        return ([], []) if with_skipped else []
    have = {int(r["item_key"]) for r in self.repo.query(
        "SELECT DISTINCT item_key FROM price_daily WHERE market_id=? AND instr(item_key,'|')=0", (market_id,))}
    names = self.repo.items([i for i in vend if i in have])
    out = []
    from ..market.expiry import DepositRisk
    risk = DepositRisk(self.repo, self.clock(), FEES)   # expected deposit loss per unit (GB-174, decision 6)
    # pass 1: every vendor item's analysis inside one per-house scope (market/prefetch.py), and the asking-price
    # test; pass 2 reads what cleared for the survivors in bulk (cleared_many), then decides as before, in order
    from ..market.prefetch import scope as _prefetch
    cands = []
    with _prefetch(self.repo, market_id, [str(i) for i in vend if i in have], self.clock()):
        for iid, (price, source, _) in vend.items():
            if iid not in have:
                continue
            a = analyse_item(self.repo, self.h, market_id, str(iid), self.clock(), (names.get(iid) or {}).get("name"))
            asks = [v for v in (a.market_value if a.live else None, a.hist_median_30d) if v]
            if not asks:
                continue
            ask = min(asks)
            if int(ask * (1 - cut)) <= price:
                continue                               # not even the asking price pays
            cands.append((iid, price, source, a, ask))
    cleared = self.cleared_many(market_id, [str(c[0]) for c in cands])
    ages = self.cheapest_listing_ages_h(market_id, {str(c[0]): c[3].observed_at for c in cands if c[3].observed_at})
    for iid, price, source, a, ask in cands:
        cl = cleared[str(iid)]
        if cl is not None:
            if not cl["units"]:
                skipped["listed above vendor price, but none sold in 7 days"] += 1
                continue
            sell, per_day, basis = min(ask, cl["sold_unit"]), cl["per_day"], "sold price (7 days, as the demand model counts sales)"
        else:
            per_day = a.demand.get("units_per_day")
            if not per_day:
                skipped["no sign it sells (needs Blizzard snapshots or two full scans)"] += 1
                continue
            sell, basis = ask, "market value (no sale prices yet)"
        if per_day < 0.5:
            skipped["sells under one every two days"] += 1
            continue
        supply_days = round((a.units or 0) / per_day, 1) if per_day else None
        if supply_days is not None and supply_days > 14:
            skipped["already 14+ days of stock listed at the current sales pace"] += 1
            continue
        stuck_h = ages.get(str(iid))
        net = int(sell * (1 - cut))
        if net <= price:
            skipped["sells, but not for more than the vendor price after the cut"] += 1
            continue
        from ..market.demand import share as _share
        daily_units = per_day * _share(a.demand)
        suggest = max(1, round(daily_units * 3))
        dep = _ah_deposit(risk, market_id, str(iid), suggest, a.demand)
        # per unit: the expected deposit lost on the suggested stack (deposit x expected expiries) / units
        dep_unit = (dep["deposit_cost"] or 0) / suggest
        if net - price - dep_unit <= 0:
            skipped["no profit after the expected deposit loss"] += 1
            continue
        info = names.get(iid) or {}
        warn = None
        if (info.get("class_id") in (2, 4) and (info.get("quality") or 0) <= 1 and sell > 5 * price):
            warn = "white/grey gear far above its vendor price: check the item page before stocking up"
        if stuck_h is not None and stuck_h >= 24:
            warn = (warn + "; " if warn else "") + f"the cheapest listing has sat unsold for {int(stuck_h)}h"
        ppu = round(net - price - dep_unit)
        out.append({**dep, "item_id": iid, "name": a.name, "vendor_price": price, "vendor_source": source,
                    "ah_value": sell, "ask": ask, "basis": basis, "deposit_per_unit": round(dep_unit, 2),
                    "profit_per_unit": ppu, "roi": round((net - price - dep_unit) / price, 3) if price else None,
                    "sold_per_day": per_day, "profit_per_day": round((net - price - dep_unit) * daily_units),
                    "supply_days": supply_days, "cheapest_age_h": stuck_h,
                    "suggest_units": suggest,
                    "demand_per_day": a.demand.get("units_per_day"), "units_listed": a.units,
                    **_xs_keys(a.demand),
                    "warn": warn, "observed_at": a.observed_at})
    _trust_rows(TrustModel(self.repo, self.h, market_id, self.clock()), out, sell="item_id", keep_basis=True)
    out = sorted(out, key=lambda x: -x["profit_per_day"])[:limit]
    if with_skipped:
        return out, [{"reason": r, "count": n} for r, n in skipped.most_common()]
    return out
'''


def _main_vendor_flips():
    ns: dict = {}
    exec(compile(textwrap.dedent(MAIN_VENDOR_FLIPS), "main_vendor_flips", "exec"), dict(vars(F)), ns)
    return ns["main_vendor_flips"]


MAIN = _main_vendor_flips()
REASONS = ("listed above vendor price, but none sold in 7 days", "no sign it sells (needs Blizzard snapshots or two full scans)",
           "sells under one every two days", "already 14+ days of stock listed at the current sales pace",
           "sells, but not for more than the vendor price after the cut", "no profit after the expected deposit loss")


def build_house(path: str, n_items: int, seed: int, now: int = PINNED) -> str:
    """A synthetic house: n_items vendor items, Blizzard snapshots every 8 h for 8 days (listings that come and go:
    sold-price evidence), a part of them also in addon scans, vendor prices from far under to above the market, stock
    from thin to many days of sales."""
    rnd = random.Random(seed)
    repo = SQLiteRepository(path)
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    ing = IngestService(repo, clock=lambda: now + HOUR)
    rows: dict[tuple, list] = {}
    for n in range(n_items):
        iid = 8_000_000 + n
        repo.upsert_item(iid, name=f"Syn {n}", quality=rnd.choice([0, 1, 1, 2]), vendor_sell=rnd.choice([1, 50, 400]),
                         class_id=rnd.choice([2, 4, 7, 9]), subclass_id=1, source="sample", verification="unverified",
                         updated_at=now)
        base = rnd.choice([300, 900, 2500, 9000, 40000])
        kind = rnd.random()
        stock = rnd.choice([1, 3, 12, 60, 400])
        vp = int(base * rnd.choice([0.2, 0.5, 0.7, 0.85, 1.0, 1.3, 2.0]))      # mostly under the market, some above
        repo.add_vendor_price(990000 + n % 7, "Syn Vendor", iid, max(1, vp), 1, False, now - DAY, "test")
        live: list[dict] = []
        if kind > 0.93:                                    # a single addon scan: no sign it sells
            rows.setdefault(("a", now - HOUR), []).append(
                {"item_id": iid, "quantity": 5, "unit_buyout": base, "auction_ref": f"one:{iid}"})
            continue
        cheap = 0.85 < kind <= 0.93                        # cheap listings sell at once, a dear one stays: sold price << ask
        if cheap:
            vp = max(1, int(base * 0.8))
            repo.add_vendor_price(990000 + n % 7, "Syn Vendor", iid, vp, 1, False, now - DAY, "test2")
        for s in range(24):
            at = now - (23 - s) * 8 * HOUR
            live = [a for a in live if rnd.random() < (0.55 if kind < 0.7 else 0.97)]
            for _ in range(rnd.choice([1, 1, 2]) * stock // 2 + 1):
                if len(live) >= stock + 1:
                    break
                live.append({"id": rnd.getrandbits(40), "item": {"id": iid}, "quantity": rnd.choice([1, 5, 20]),
                             "unit_price": max(1, int(base * rnd.uniform(0.9, 1.4))), "time_left": rnd.choice(["SHORT", "LONG", "VERY_LONG"])})
            if cheap:
                live = [a for a in live if a["unit_price"] > base]
                live += [{"id": rnd.getrandbits(40), "item": {"id": iid}, "quantity": 5, "unit_price": int(base * 0.5),
                          "time_left": "LONG"} for _ in range(3)]
                if not any(a["unit_price"] > base for a in live):
                    live.append({"id": rnd.getrandbits(40), "item": {"id": iid}, "quantity": 5, "unit_price": int(base * 1.6),
                                 "time_left": "LONG"})
            if kind < 0.85 or cheap or s > 18:                      # 15% of items have no Blizzard snapshots until the last days
                rows.setdefault(("b", at), []).extend(dict(a) for a in live)
            if kind > 0.5 and s % 3 == 0:                  # addon scans too
                rows.setdefault(("a", at), []).extend(
                    {"item_id": iid, "quantity": a["quantity"], "unit_buyout": a["unit_price"],
                     "auction_ref": f"{s}:{a['id']}"} for a in live)
    for (src, at), obs in sorted(rows.items()):
        if src == "b":
            ing.import_bytes("blizzard_api", json.dumps({"auctions": obs}).encode(), market_id=HORDE, observed_at=at,
                             scope="commodities", note="SYN")
        else:
            ing.import_bytes("addon", json.dumps({"observed_at": at, "complete": True, "observations": obs},
                                                 sort_keys=True).encode(), parser="json", market_id=HORDE, scope="all", note="SYN")
    # sale-mail deposits for ~60% of the vendor items (own generator: the draws above are unchanged): the expected
    # deposit loss then reaches "no profit after the expected deposit loss"
    drnd = random.Random(seed * 7 + 1)
    repo.conn.execute("INSERT INTO character (name, region) VALUES ('Dep', 'us')")
    cid = repo.conn.execute("SELECT max(character_id) FROM character").fetchone()[0]
    for n in range(n_items):
        if drnd.random() < 0.6:
            per = drnd.choice([1, 50, 500, 5000, 50000])
            for j in range(3):
                repo.conn.execute(
                    "INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, quantity, deposit, fingerprint) "
                    "VALUES (?,?,?,?,?,?,?,?)", (cid, "sale", now - j * DAY, HORDE, 8_000_000 + n, 5, per * 5, f"fp{seed}-{n}-{j}"))
    repo.commit()
    S.Services(repo, lambda: now).refresh_rollups(0)
    repo.close()
    return path


def _run(path: str, now: int, market: str, limit: int, which: str, spy: list | None = None):
    """vendor_flips(with_skipped=True) of main (which='main') or of the code under test, from cold memos; spy gets the
    key list of every cheapest_listing_ages_h call."""
    repo = SQLiteRepository(path)
    svc = S.Services(repo, clock=lambda: now)
    mp = pytest.MonkeyPatch()
    if spy is not None:
        real = S.Services.cheapest_listing_ages_h

        def counted(self, market_id, at_by_key, *a, **k):
            spy.append(list(at_by_key))
            return real(self, market_id, at_by_key, *a, **k)
        mp.setattr(S.Services, "cheapest_listing_ages_h", counted)
    try:
        fn = (lambda: MAIN(svc, market, limit, True)) if which == "main" else (lambda: svc.vendor_flips(market, limit, True))
        return HC._with_context(True, fn)
    finally:
        mp.undo()
        repo.close()


@pytest.mark.parametrize("hour", [0.5, 3.0, 13.0, 23.5])
def test_vendor_flips_equal_main_on_the_house_context_sample(tmp_path, hour):
    """The sample at several pinned hours (which items survive depends on the hour), both houses, skipped included."""
    now = PINNED // DAY * DAY + int(hour * HOUR)
    was = HC.NOW[0]
    mp = pytest.MonkeyPatch()
    mp.setattr("time.time", lambda: now / 1000)
    try:
        path = HC._make_sample(str(tmp_path / "s.db"), now)
        for m in (HORDE, NEUTRAL):
            for limit in (25, 2):
                want = _run(path, HC.NOW[0], m, limit, "main")
                got = _run(path, HC.NOW[0], m, limit, "new")
                assert got == want, (m, limit)
                assert [r['reason'] for r in got[1]] == [r['reason'] for r in want[1]]
    finally:
        mp.undo()
        HC.NOW[0] = was


# seed -> (skip reasons reached, "no profit after the expected deposit loss" skips, a tie in the counts): the order of
# `skipped` only shows where counts tie and the last reason needs deposits, so together the houses must have both
EXPECT = {21: (6, 3, True), 23: (4, 2, True), 26: (2, 0, False), 28: (4, 3, True), 32: (5, 1, True), 33: (4, 0, True)}
SEEDS = list(EXPECT)
assert sum(t for _, _, t in EXPECT.values()) >= 2 and max(r for r, _, _ in EXPECT.values()) == len(REASONS)
assert sum(d for _, d, _ in EXPECT.values()) > 0


@pytest.mark.parametrize("seed", SEEDS)
def test_vendor_flips_equal_main_on_random_houses_and_ages_see_only_survivors(tmp_path, seed):
    """A randomised house of 30 vendor items filtered at every stage: the same rows and `skipped` (counts, order, as
    list) as main's one loop, and the bulk ages call gets exactly the survivors of the filters before the age."""
    path = build_house(str(tmp_path / "h.db"), 30, seed)
    want = _run(path, PINNED + HOUR, HORDE, 10_000, "main")
    spy: list = []
    cand_spy: list = []
    mp = pytest.MonkeyPatch()
    real_cleared = S.Services.cleared_many

    def seen(self, market_id, keys, *a, **k):
        cand_spy.append(list(keys))
        return real_cleared(self, market_id, keys, *a, **k)
    mp.setattr(S.Services, "cleared_many", seen)
    try:
        got = _run(path, PINNED + HOUR, HORDE, 10_000, "new", spy)
    finally:
        mp.undo()
    assert got == want
    rows, skipped = got
    reasons = {s["reason"] for s in skipped}
    assert len(rows) >= 1, (len(rows), reasons)
    # the house still reaches what it was chosen for (frozen, measured on main's loop too: the outputs are equal)
    assert (len(reasons), sum(s["count"] for s in skipped if s["reason"] == REASONS[5]),
            len({s["count"] for s in skipped}) < len(skipped)) == EXPECT[seed], (seed, reasons)
    assert reasons <= set(REASONS)
    assert [s["reason"] for s in skipped] == [s["reason"] for s in want[1]]
    assert _run(path, PINNED + HOUR, HORDE, 3, "new") == _run(path, PINNED + HOUR, HORDE, 3, "main")
    # one bulk call; its keys are the survivors of the filters before the age, not every candidate
    assert len(spy) == 1 and len(cand_spy) == 1
    pre_age_skips = sum(s["count"] for s in skipped if s["reason"] in REASONS[:4])
    assert set(spy[0]) <= set(cand_spy[0])
    assert len(spy[0]) <= len(cand_spy[0]) - pre_age_skips, (len(spy[0]), len(cand_spy[0]), pre_age_skips)
    assert len(spy[0]) < len(cand_spy[0])                                          # fewer keys than candidates
    assert {r["item_id"] for r in rows} <= {int(k) for k in spy[0]}
