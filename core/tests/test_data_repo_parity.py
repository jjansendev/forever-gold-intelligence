"""Code duplicated between the data repo's fetcher (data-repo/, run by a GitHub Action with only the
standard library and no Gold Intel import) and the app (P6-03, GI-097, ARC-006). The copies are kept by
convention; these tests are the convention.

  byte-identical copies   data-repo/lifecycle.py == core market/lifecycle.py (hash)
  re-implementations      fetch.snapshot_stats ~ market/stats.snapshot_stats   (test_hub_history.py)
                          fetch.fold_day       ~ market/history.rollup_day
                          fetch._variant       ~ ingest/variants.blizzard      (item keys)
                          fetch.parse_house    ~ ingest/parsers.parse_blizzard_house
"""
from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path

import pytest

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest import variants
from goldintel.ingest.parsers import parse_blizzard_house
from goldintel.ingest.service import IngestService
from goldintel.market.history import HistoryService
from goldintel.markets import canonical_market

from test_hub import fetch

ROOT = Path(__file__).resolve().parents[2]
IDENTICAL = [("data-repo/lifecycle.py", "core/goldintel/market/lifecycle.py")]
DAY = 86_400_000


@pytest.mark.parametrize("a,b", IDENTICAL)
def test_copies_are_byte_identical(a, b):
    ha, hb = (hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in (a, b))
    assert ha == hb, f"{a} and {b} have drifted apart: copy one over the other (they must stay identical)"


def _rand_item(rnd):
    item = {"id": rnd.randint(1, 50)}
    if rnd.random() < 0.5:
        item["bonus_lists"] = rnd.sample([5, 1, 6654, 1641, 3524, 12], rnd.randint(0, 3))
    if rnd.random() < 0.6:
        item["modifiers"] = [{"type": t, "value": rnd.randint(1, 80)}
                             for t in rnd.sample([28, 9, 29, 30, 3, 100], rnd.randint(0, 3))]
    return item


def test_item_variant_keys_match_the_app():
    """The data repo's history and demand files key items like the app does (the per-auction modifier
    28 dropped, modifiers in the app's order). They used to keep 28 and sort modifiers numerically, so a
    gear item's history landed under 'id|bz:;28=N' keys that no app page ever reads."""
    rnd = random.Random(11)
    for _ in range(2000):
        it = _rand_item(rnd)
        assert fetch._variant(it) == variants.blizzard(it.get("bonus_lists"), it.get("modifiers")), it
    assert fetch._variant({"id": 1, "modifiers": [{"type": 28, "value": 7}]}) is None
    assert fetch._variant({"id": 1, "bonus_lists": [5, 1], "modifiers": [{"type": 9, "value": 60},
                                                                         {"type": 29, "value": 1}]}) == "bz:1.5;29=1,9=60"


def _auctions(rnd, n):
    out = []
    for i in range(n):
        a = {"id": 10_000 + i, "item": _rand_item(rnd), "quantity": rnd.randint(1, 20), "time_left": rnd.choice(
            ["SHORT", "LONG", "very_long", None])}
        r = rnd.random()
        if r < 0.6:
            a["unit_price"] = rnd.randint(1, 90_000)
        elif r < 0.9:
            a["buyout"] = rnd.randint(1, 900_000)
        if rnd.random() < 0.03:
            a["quantity"] = "x"                      # malformed: both skip it
        out.append(a)
    return out


def test_parse_house_matches_the_apps_parser():
    rnd = random.Random(5)
    raw = json.dumps({"auctions": _auctions(rnd, 600)}).encode()
    listings, refs = fetch.parse_house(raw)
    ours = parse_blizzard_house(raw)
    app_refs = {o.auction_ref: (str(o.item_id) if not o.variant else f"{o.item_id}|{o.variant}", o.quantity, o.unit_buyout)
                for o in ours.observations}
    assert {k: v[:3] for k, v in refs.items()} == app_refs
    app_listings: dict = {}
    for o in ours.observations:
        if o.unit_buyout is not None:
            k = str(o.item_id) if not o.variant else f"{o.item_id}|{o.variant}"
            app_listings.setdefault(k, []).append((o.unit_buyout, o.quantity))
    assert listings == app_listings


def test_fold_day_matches_rollup_day(tmp_path):
    """One item, one source, one UTC day of snapshots: the data repo's daily row == the app's rollup."""
    rnd = random.Random(3)
    repo = SQLiteRepository(str(tmp_path / "gi.db"))
    m = canonical_market("us", "pvp", "horde")
    repo.upsert_market(m)
    day = 20_400
    h = HistoryService(repo)
    for trial in range(25):
        key = str(1000 + trial)
        snaps = []
        for k in range(rnd.randint(1, 12)):
            ts = day * DAY + k * 3_600_000 + 60_000 * trial
            base = rnd.randint(50, 20_000)
            rows = [(max(1, int(base * rnd.choice([1, 1.05, 0.95, 0.02, 40, rnd.random() * 2]))), rnd.randint(1, 30))
                    for _ in range(rnd.randint(1, 15))]
            snaps.append(fetch.snapshot_stats(rows))
            doc = {"auctions": [{"id": trial * 1_000_000 + k * 1000 + i, "item": {"id": int(key)}, "quantity": q,
                                 "unit_price": u, "time_left": "LONG"} for i, (u, q) in enumerate(rows)]}
            IngestService(repo, clock=lambda: ts + 1000).import_bytes(
                "blizzard_api", json.dumps(doc).encode(), market_id=m.market_id, observed_at=ts)
        ours = h.rollup_day(m.market_id, key, day)
        theirs = fetch.fold_day([s for s in snaps if s])
        assert theirs[:10] == [ours["min_unit"], ours["p10_unit"], ours["median_unit"], ours["mean_unit"],
                               ours["max_unit"], ours["market_value"], ours["units_listed"], ours["listings"],
                               ours["snapshots"], ours["outliers_removed"]], key
    repo.close()
