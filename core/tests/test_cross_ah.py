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


def test_demand_from_scan_churn_and_markers():
    from goldintel.market.analysis import estimate_demand
    svc = build()
    ing = IngestService(svc.repo, clock=lambda: NOW)
    # two more Horde scans 6h apart: two of the three 20-stacks of CHEAP_AT_NEUTRAL disappear
    ts1, ts2 = NOW - 7 * H, NOW - H // 2
    for ts, n, tag in ((ts1, 3, "c1"), (ts2, 1, "c2")):
        obs = [{"item_id": CHEAP_AT_NEUTRAL, "quantity": 20, "unit_buyout": 3000 + i, "auction_ref": f"{tag}:{i}"}
               for i in range(n)]
        ing.import_bytes("addon", json.dumps({"observed_at": ts, "complete": True, "observations": obs},
                                             sort_keys=True).encode(), parser="json", market_id=HORDE, scope="all")
    d = estimate_demand(svc.repo, HORDE, str(CHEAP_AT_NEUTRAL), NOW)
    assert d["method"] == "scan_churn_upper_bound" and d["units_per_day"] > 0
    svc.refresh_rollups(NOW - 10 * DAY_MS)
    o = next(o for o in svc.cross_ah(HORDE)["opportunities"] if o["item_key"] == str(CHEAP_AT_NEUTRAL))
    m = o["sell_demand"]
    assert m["level"] in ("low", "medium", "high") and m["units_per_day"] == d["units_per_day"]
    assert m["days_to_sell"] == round(o["units"] / (m["units_per_day"] * 0.25), 1)
    assert "your scans" in m["method"] and o["buy_demand"]["level"]
    assert any("Demand at the Horde house" in e for e in o["explanation"])


def test_capital_limits_units_to_what_you_can_buy():
    svc = build()
    full = {(o["item_key"], o["direction"]): o for o in svc.cross_ah(HORDE)["opportunities"]}
    a_full = full[(str(CHEAP_AT_NEUTRAL), "neutral -> horde")]
    assert a_full["limited_by"] in ("demand", "listings") and a_full["units_max"] == a_full["units"]

    r = svc.cross_ah(HORDE, capital=25_000)          # 2g 50s
    by = {(o["item_key"], o["direction"]): o for o in r["opportunities"]}
    a = by[(str(CHEAP_AT_NEUTRAL), "neutral -> horde")]
    assert a["limited_by"] == "capital" and a["cost"] <= 25_000 and a["units"] == 24   # 1000c each, cheapest 20 + 4 at 1001c
    assert a["units_max"] == a_full["units"] and "tiers" not in a
    assert any("Your capital" in line for line in a["explanation"])

    p = r["plan"]
    assert p["spent"] + p["left"] == 25_000 and p["spent"] <= 25_000
    assert sum(x["cost"] for x in p["rows"]) == p["spent"]
    # Best return per gold first: 1000c -> 4000c less 15% (+2400c/unit) beats 1000c -> 3000c less 5% (+1850c).
    assert p["rows"][0]["direction"] == "horde -> neutral"


def test_capital_plan_respects_share_per_item():
    svc = build()
    p = svc.cross_ah(HORDE, capital=40_000, max_share=0.5)["plan"]
    assert all(x["cost"] <= 20_000 for x in p["rows"]) and len(p["rows"]) == 2


def test_capital_too_small_for_one_unit():
    svc = build()
    r = svc.cross_ah(HORDE, capital=500)
    assert r["opportunities"] == [] and any("capital" in x["reason"] for x in r["rejection_reasons"])


def test_capital_plan_uses_only_rows_that_pass_the_filters():
    svc = build()
    p = svc.cross_ah(HORDE, capital=40_000, plan_filter={"dir": "neutral_to_faction"})["plan"]
    assert p["rows"] and all(r["direction"].startswith("neutral") for r in p["rows"])
    assert sum(r["cost"] for r in p["rows"]) == p["spent"]
    none = svc.cross_ah(HORDE, capital=40_000, plan_filter={"demand": "high"})["plan"]
    assert none["rows"] == [] and none["spent"] == 0 and none["profit"] == 0
