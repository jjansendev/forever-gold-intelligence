"""Flip scan covers every item with a current price (services/flips.py). SYNTHETIC ids and prices.

`flips()` used to evaluate only the `limit_items` (400) items with the most units listed, so a thin,
valuable item was never looked at. The default now scans every item with a daily price in the last 30 days;
a positive limit_items keeps the old behaviour. Covered: an opportunity outside the busiest N, the old
limit, random-enchant variants counted not scanned, items without a current price (stale) and without
history (missing prices), a zero-volume item, an extreme lone listing, the WATCH-row cap, rejection reasons."""
import json

import pytest

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.market.demand import add_rows
from goldintel.market.history import epoch_day
from goldintel.market.lifecycle import FIELDS
from goldintel.markets import canonical_market as cm
from goldintel.services import Services

NOW = 1_795_000_000_000
H = 3_600_000
TODAY = epoch_day(NOW)
HERE = cm("us", "pvp", "horde")
M = HERE.market_id
BUSY = [9_900_001, 9_900_002, 9_900_003]         # thousands of units listed, priced at their median: no flip
THIN, DEAD, LONE, STALE, NEW, VARIANT = 9_900_010, 9_900_011, 9_900_012, 9_900_013, 9_900_014, 9_900_015


def _day(repo, key, day, value, units):
    repo.save_price_daily({"market_id": M, "item_key": str(key), "day": day, "min_unit": value, "p10_unit": value,
                           "median_unit": value, "mean_unit": value, "max_unit": value, "market_value": value,
                           "units_listed": units, "listings": 8, "snapshots": 4, "outliers_removed": 0,
                           "sources": "blizzard_api", "confidence": 0.8, "computed_at": NOW})


def _demand(repo, key, day, sold):
    row = dict.fromkeys(FIELDS, 0)
    row.update(sales_est=float(sold), sales_lo=0, sales_hi=sold, partial=0, early=sold, events=max(1, sold),
               span_ms=24 * H, pairs=24, rough_pairs=0, max_gap_ms=H, sold_value=sold * 100)
    add_rows(repo, M, day, "own", {str(key): [row[f] for f in FIELDS]}, replace=True)


def _build():
    repo = SQLiteRepository()
    repo.upsert_market(HERE)
    auctions, n = [], [0]

    def listing(item, qty, unit):
        n[0] += 1
        auctions.append({"id": n[0], "item": {"id": item}, "quantity": qty, "unit_price": unit, "time_left": "VERY_LONG"})

    def history(key, price, units, sold, days=20, upto=0):
        for d in range(days + upto, upto - 1, -1):
            _day(repo, key, TODAY - d, price, units)
            _demand(repo, key, TODAY - d, sold)
    for it in BUSY:                                           # steady, busy, nothing below the buy price
        history(it, 1000, 5000, 400)
        for j in range(5):
            listing(it, 1000, 1000 + j)
    history(THIN, 10_000, 12, 20)                             # 12 units listed, median 100s, sells 20 a day ...
    listing(THIN, 3, 6000)                                    # ... and 3 units sit at 60s today
    for j in range(3):
        listing(THIN, 3, 10_000 + j)
    history(DEAD, 10_000, 12, 0)                              # the same picture, but nothing ever sells
    listing(DEAD, 3, 6000)
    for j in range(3):
        listing(DEAD, 3, 10_000 + j)
    history(LONE, 1000, 12, 20)                               # only one listing, at 50x the median
    listing(LONE, 1, 50_000)
    history(STALE, 10_000, 12, 20, upto=3)                    # last priced 3 days ago, not listed now
    _day(repo, NEW, TODAY, 6000, 3)                           # first seen today: no history to compare with
    listing(NEW, 3, 6000)
    _day(repo, f"{VARIANT}|bz:1234;", TODAY, 6000, 1)         # a random-enchant variant of a gear item
    IngestService(repo, clock=lambda: NOW).import_bytes(
        "blizzard_api", json.dumps({"auctions": auctions}).encode(), market_id=M, observed_at=NOW - H,
        scope="commodities")
    repo.commit()
    return repo


@pytest.fixture()
def svc(monkeypatch):
    from goldintel import services as SV
    from goldintel.market import analysis as AN
    AN.invalidate()
    monkeypatch.setattr(SV, "MEMO_ENABLED", [False])
    return Services(_build(), clock=lambda: NOW)


def test_default_scans_every_item_with_a_current_price(svc):
    old = svc.flips(M, "aggressive", limit_items=3)           # the old way: the 3 busiest items
    assert old["evaluated"] == 3 and old["opportunities"] == []
    assert old["scan"]["all_items"] is False and old["scan"]["limit_items"] == 3
    new = svc.flips(M, "aggressive")
    assert [o["item_key"] for o in new["opportunities"]] == [str(THIN)]
    o = new["opportunities"][0]
    assert o["units_available"] == 3 and o["acquisition_cost"] == 18_000 and o["expected_net_profit"] > 0
    assert {"conf", "age", "basis", "flags", "quote"} <= set(o)                # the row's trust fields, as before
    assert new["scan"]["all_items"] is True and new["scan"]["limit_items"] is None
    assert "every item with a daily price in the last 30 days" in new["scan"]["basis"]
    # limit_items=0 means all as well; the result keeps its shape
    zero = svc.flips(M, "aggressive", limit_items=0)
    assert zero["evaluated"] == new["evaluated"] and set(old) == set(new)
    for k in ("strategy", "opportunities", "signals", "evaluated", "rejected", "rejection_reasons", "fees"):
        assert k in new


def test_what_is_scanned_and_what_is_left_out(svc):
    new = svc.flips(M, "aggressive")
    # BUSY x3, THIN, DEAD, LONE, NEW and STALE are evaluated; STALE (last priced 3 days ago, not listed now)
    # is rejected for having no current price, never offered
    assert any(r["reason"] == "no current price" for r in new["rejection_reasons"])
    keys = {o["item_key"] for o in new["opportunities"]} | {s["item_key"] for s in new["signals"]}
    assert str(STALE) not in keys
    # a small house: the 400 busiest keys of the old scan are still covered, so its one variant is evaluated too
    assert new["evaluated"] == 9 and new["scan"]["variants_skipped"] == 0


def test_variants_beyond_the_old_scan_are_counted_not_scanned(svc, monkeypatch):
    monkeypatch.setattr(type(svc), "LEGACY_SCAN_ROWS", 3)     # as on a big house: the busiest keys are all items
    new = svc.flips(M, "aggressive")
    assert new["evaluated"] == 8                              # every item key; the variant is not among the busiest 3
    assert new["scan"]["variants_skipped"] == 1 and "(1 priced today or yesterday)" in new["scan"]["basis"]
    keys = {o["item_key"] for o in new["opportunities"]} | {s["item_key"] for s in new["signals"]}
    assert not any("|" in k for k in keys)
    assert [o["item_key"] for o in new["opportunities"]] == [str(THIN)]


def test_zero_volume_lone_listing_and_missing_history_create_no_opportunity(svc):
    new = svc.flips(M, "aggressive")
    got = {o["item_key"] for o in new["opportunities"]}
    assert not got & {str(DEAD), str(LONE), str(NEW)}
    reasons = {r["reason"]: r["count"] for r in new["rejection_reasons"]}
    assert new["rejected"] == sum(reasons.values()) == 8      # every key but THIN, each with its reason
    assert any("history" in r for r in reasons), reasons      # NEW: needs days of history
    assert any("demand" in r or "sales" in r for r in reasons), reasons        # DEAD: nothing sells
    assert reasons.get("no listings at or below the buy price") == 3           # BUSY x3: priced at their median
    assert sum(reasons.values()) - 3 == 5                      # DEAD, NEW, LONE, STALE and the variant, each for its own reason


def test_watch_rows_are_capped_but_real_signals_are_all_kept(svc, monkeypatch):
    full = svc.flips(M, "aggressive")
    assert full["signals_watch_omitted"] == 0
    buy = [s for s in full["signals"] if s["signal"] == "BUY_NOW"]
    assert [s["item_key"] for s in buy] == [str(THIN)]
    monkeypatch.setattr(type(svc), "SIGNAL_WATCH_ROWS", 2)    # only the 2 busiest items keep their WATCH row
    capped = svc.flips(M, "aggressive")
    assert capped["signals_watch_omitted"] > 0
    assert len(capped["signals"]) + capped["signals_watch_omitted"] == len(full["signals"])
    assert [s["item_key"] for s in capped["signals"] if s["signal"] == "BUY_NOW"] == [str(THIN)]
    assert capped["opportunities"] == full["opportunities"]


def test_unknown_strategy_still_raises(svc):
    with pytest.raises(ValueError):
        svc.flips(M, "nope")
