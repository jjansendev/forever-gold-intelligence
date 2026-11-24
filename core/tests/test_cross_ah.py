"""Flips between the neutral and a faction auction house. All ids/prices are SYNTHETIC."""
import json

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.market.history import DAY_MS
from goldintel.markets import canonical_market
from goldintel.services import Services

NOW = 1_795_000_000_000
H = 3_600_000
HORDE, NEUTRAL = "forever.us.pvp.horde", "forever.us.pvp.neutral"
CHEAP_AT_NEUTRAL, CHEAP_AT_HORDE, SAME, STALE = 9_100_001, 9_100_002, 9_100_003, 9_100_004


def scan(ing, market, ts, prices, tag):
    obs = []
    for item, unit in prices.items():
        for i in range(3):
            obs.append({"item_id": item, "quantity": 20, "unit_buyout": unit + i, "auction_ref": f"{tag}:{item}:{i}"})
    ing.import_bytes("addon", json.dumps({"observed_at": ts, "complete": True, "observations": obs},
                                         sort_keys=True).encode(), parser="json", market_id=market, scope="all")


def build():
    repo = SQLiteRepository()
    for f in ("horde", "neutral"):
        repo.upsert_market(canonical_market("us", "pvp", f))
    ing = IngestService(repo, clock=lambda: NOW)
    for d in range(6, -1, -1):
        ts = NOW - d * DAY_MS - H
        scan(ing, HORDE, ts, {CHEAP_AT_NEUTRAL: 3000, CHEAP_AT_HORDE: 1000, SAME: 2000, STALE: 1000}, f"h{d}")
        neutral = {CHEAP_AT_NEUTRAL: 1000, CHEAP_AT_HORDE: 4000, SAME: 2000}
        if d >= 3:
            neutral[STALE] = 100                  # only seen in old neutral scans
        scan(ing, NEUTRAL, ts - H, neutral, f"n{d}")
    svc = Services(repo, clock=lambda: NOW)
    svc.refresh_rollups(NOW - 10 * DAY_MS)
    return svc


def test_finds_flips_in_both_directions_after_the_right_cut():
    svc = build()
    r = svc.cross_ah(HORDE)
    assert r["pairs"][0]["neutral_market"] == NEUTRAL and r["pairs"][0]["neutral_last_scan"]
    by = {(o["item_key"], o["direction"]): o for o in r["opportunities"]}
    assert set(by) == {(str(CHEAP_AT_NEUTRAL), "neutral -> horde"), (str(CHEAP_AT_HORDE), "horde -> neutral")}

    a = by[(str(CHEAP_AT_NEUTRAL), "neutral -> horde")]
    assert a["sell_unit"] == 3000 and a["cut_rate"] == 0.05      # sells at the faction house: 5%
    assert a["units"] > 0 and 1000 * a["units"] <= a["cost"] <= a["buy_below"] * a["units"]
    assert a["profit"] == a["units"] * 3000 - a["cut_total"] - a["cost"]

    b = by[(str(CHEAP_AT_HORDE), "horde -> neutral")]
    assert b["cut_rate"] == 0.15 and b["sell_unit"] == 4000      # sells at the neutral house: 15%
    assert b["cut_total"] == -(-b["units"] * 4000 * 15 // 100)


def test_rejections_are_explained():
    svc = build()
    reasons = {x["reason"] for x in svc.cross_ah(HORDE)["rejection_reasons"]}
    assert "not cheap enough at the Neutral house" in reasons or "not cheap enough at the Horde house" in reasons
    assert "no current scan of the Neutral house" in reasons        # STALE: neutral data is days old


def test_quantity_capped_by_what_the_other_house_can_absorb():
    svc = build()
    o = next(o for o in svc.cross_ah(HORDE)["opportunities"] if o["direction"] == "neutral -> horde")
    assert o["units"] <= 30                                            # half of the ~60 units normally listed
    assert any("capped at" in e.lower() for e in o["explanation"])


def test_neutral_market_pairs_with_faction_markets_and_no_neutral_data_is_reported():
    svc = build()
    assert svc.house_pairs(NEUTRAL) == [(HORDE, NEUTRAL)]
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "alliance"))
    r = Services(repo, clock=lambda: NOW).cross_ah("forever.us.pvp.alliance")
    assert r["pairs"][0]["neutral_last_scan"] is None and r["opportunities"] == []
