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
    # the price steps by a copper every other scan: yesterday's listings are gone (sold: demand evidence,
    # which every flip needs, GI-013)
    step = int(tag[1:]) % 2 if tag[1:].isdigit() else 0
    for item, unit in prices.items():
        for i in range(3):
            obs.append({"item_id": item, "quantity": 20, "unit_buyout": unit + i + step, "auction_ref": f"{tag}:{item}:{i}"})
    ing.import_bytes("addon", json.dumps({"observed_at": ts, "complete": True, "observations": obs},
                                         sort_keys=True).encode(), parser="json", market_id=market, scope="all")


def build(now=NOW):
    """`now`: the scans' clock. A test whose code reads the real clock (a worker) passes the current time."""
    NOW = now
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
    # (market impact applies now that the faction house has a sales estimate)
    assert abs(a["profit_if_all_sell"] - (a["units"] * 3000 - a["impact_cost"] - a["cut_total"] - a["cost"])) <= 1
    assert a["profit"] <= a["profit_if_all_sell"] and a["sell_through"]["sold_share"] is not None   # an expectation

    b = by[(str(CHEAP_AT_HORDE), "horde -> neutral")]
    assert b["cut_rate"] == 0.15 and b["sell_unit"] == 4000      # sells at the neutral house: 15%
    gross = b["units"] * 4000 - b["impact_cost"]                  # after market impact (rounding: +-1c)
    assert abs(b["cut_total"] - -(-gross * 15 // 100)) <= 1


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
    assert m["days_to_sell"] == round(o["units"] / (d["sizing_per_day"] * 0.25), 1)
    assert "your scans" in m["method"] and o["buy_demand"]["level"]
    assert any("Demand at the Horde house" in e for e in o["explanation"])


def test_capital_limits_units_to_what_you_can_buy():
    svc = build()
    full = {(o["item_key"], o["direction"]): o for o in svc.cross_ah(HORDE)["opportunities"]}
    a_full = full[(str(CHEAP_AT_NEUTRAL), "neutral -> horde")]
    assert a_full["limited_by"] in ("demand", "listings") and a_full["units_max"] == a_full["units"]

    r = svc.cross_ah(HORDE, capital=2_500)          # 25s
    by = {(o["item_key"], o["direction"]): o for o in r["opportunities"]}
    a = by[(str(CHEAP_AT_NEUTRAL), "neutral -> horde")]
    assert a["limited_by"] == "capital" and a["cost"] <= 2_500 and a["units"] == 2     # 1000c each (demand caps it at 3)
    assert a["units_max"] == a_full["units"] and "tiers" not in a
    assert any("Your capital" in line for line in a["explanation"])

    p = r["plan"]
    assert p["spent"] + p["left"] == 2_500 and p["spent"] <= 2_500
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


QUEST_LUA = r'''-- AUTO GENERATED FILE! DO NOT EDIT!
QuestieDB.questKeys = { ['name'] = 1 }
QuestieDB.questData = [[return {
[9001] = {"Bring the Goods",{{1}},{{1}},12,13,178,nil,{"Bring 10 Synthetic Goods to Grunt Sample."},nil,{nil,nil,{{9100001}}},nil,nil,nil,nil,nil,nil,-141},
[9002] = {"Donation",{{2}},{{2}},50,60,nil,nil,{"Bring 20 Synthetic Goods."},nil,{nil,nil,{{9100001,"Synthetic Goods"}}},nil,nil,nil,nil,nil,nil,1,nil,nil,nil,nil,nil,8,1},
[9003] = {"Escort \"Them\"",{{3}},nil,20,22,77,nil,{"Keep them alive."},nil,{{{5,"Rescue"}}},nil,nil,nil,nil,nil,nil,1,nil,nil,nil,{9100002}},
[9004] = {"Kill only",{{3}},nil,20,22,77,nil,nil,nil,{{{5}}}},
}]]
'''


def test_quest_data_parse_and_cross_flip_tags():
    from goldintel.sources import questdb
    rows = questdb.quest_items(QUEST_LUA)
    by = {(r[0], r[1]): r for r in rows}
    assert set(by) == {(9100001, 9001), (9100001, 9002), (9100002, 9003)}       # objectives + required source items
    assert by[(9100001, 9001)][5] == "horde" and by[(9100001, 9002)][5] == "both" and by[(9100002, 9003)][5] == "alliance"
    assert by[(9100001, 9002)][6] == 1 and by[(9100002, 9003)][2] == 'Escort "Them"'
    assert questdb.count_needed("Bring 10 Linen Cloth and the 6 Charged Rift Gems to X.", "Charged Rift Gem") == 6
    svc = build()
    svc.repo.upsert_item(CHEAP_AT_NEUTRAL, name="Synthetic Goods", source="test", updated_at=0)
    questdb.save(svc.repo, rows)
    r = svc.cross_ah(HORDE)
    o = next(o for o in r["opportunities"] if o["item_key"] == str(CHEAP_AT_NEUTRAL))
    u = o["quest"]
    assert u["quests"] == 2 and u["horde"] == 1 and u["both"] == 1 and u["repeatable"] == 1
    assert {q["count"] for q in u["examples"]} == {10, 20}
    assert any("2 quests" in e for e in o["explanation"])
    other = next(o for o in r["opportunities"] if o["item_key"] == str(CHEAP_AT_HORDE))
    assert other["quest"]["alliance"] == 1                           # sold at Neutral: anyone can buy it there
    assert not questdb.favours(other["quest"], "horde") and questdb.favours(u, "horde")
    p = svc.cross_ah(HORDE, capital=100_000, plan_filter={"quest": "side"})["plan"]
    assert {x["item_key"] for x in p["rows"]} == {str(CHEAP_AT_NEUTRAL), str(CHEAP_AT_HORDE)}
    questdb.save(svc.repo, [r for r in rows if r[0] == CHEAP_AT_NEUTRAL])
    p = svc.cross_ah(HORDE, capital=100_000, plan_filter={"quest": "all"})["plan"]
    assert {x["item_key"] for x in p["rows"]} == {str(CHEAP_AT_NEUTRAL)}


def test_quest_sync_weekly_and_failure(tmp_path):
    from goldintel.sources import questdb
    from goldintel.sources.http import HttpClient, Response
    db = str(tmp_path / "q.db")
    SQLiteRepository(db).close()
    calls = []

    def ok(method, url, headers, body, timeout):
        calls.append(url)
        return Response(200, QUEST_LUA.encode())
    t = [NOW]
    st = questdb.run_sync(db, http=HttpClient(ok, retries=0), clock=lambda: t[0])
    assert st["state"] == "complete" and st["rows"] == 3 and calls == [questdb.URL]
    t[0] += 3 * 24 * H
    questdb.run_sync(db, http=HttpClient(ok, retries=0), clock=lambda: t[0])
    assert len(calls) == 1                                         # not again within a week

    def bad(method, url, headers, body, timeout):
        return Response(200, b"nonsense")
    st = questdb.run_sync(db, http=HttpClient(bad, retries=0), clock=lambda: t[0], force=True)
    assert st["state"] == "waiting" and "unavailable" in st["message"]
    assert SQLiteRepository(db).one("SELECT COUNT(*) n FROM quest_item")["n"] == 3     # old data kept


def test_spending_plan_from_the_cart_only(tmp_path):
    svc = build()
    full = svc.cross_ah(HORDE)["opportunities"]
    keys = {(o["item_key"], o["direction"]) for o in full}
    assert (str(CHEAP_AT_NEUTRAL), "neutral -> horde") in keys and (str(CHEAP_AT_HORDE), "horde -> neutral") in keys
    # nothing in the cart: an empty plan that says so
    r = svc.cross_ah(HORDE, capital=1_000_000, plan_filter={"from_cart": True})
    assert r["plan_cart"]["items"] == 0 and r["plan"]["rows"] == []
    # only the cart's item, capped at the cart's quantity; a cart item that isn't a flip today is reported
    svc.repo.set_setting("cart", [
        {"k": "a", "group": "cross", "id": CHEAP_AT_HORDE, "q": 4, "max": 2000, "from": "horde", "to": "neutral", "name": "B"},
        {"k": "b", "group": "cross", "id": SAME, "q": 5, "max": 2000, "from": "neutral", "to": "horde", "name": "Same"},
        {"k": "c", "group": "craft", "id": CHEAP_AT_NEUTRAL, "q": 9, "max": 2000, "from": "horde", "to": ""}])
    r = svc.cross_ah(HORDE, capital=1_000_000, plan_filter={"from_cart": True})
    rows = r["plan"]["rows"]
    # the cart's 4, within what demand at the Neutral house takes in 3 days (3 units)
    assert [x["item_key"] for x in rows] == [str(CHEAP_AT_HORDE)] and rows[0]["units"] == 3
    assert r["plan_cart"]["used"] == 1 and [m["name"] for m in r["plan_cart"]["missing"]] == ["Same"]
    # without from_cart the plan picks from every flip as before
    assert len(svc.cross_ah(HORDE, capital=1_000_000)["plan"]["rows"]) == 2


def test_cart_changes_reuse_the_evaluation(monkeypatch):
    svc = build()
    calls = []
    real = svc._cross_evaluate
    monkeypatch.setattr(svc, "_cross_evaluate", lambda *a: calls.append(1) or real(*a))
    svc.cross_ah(HORDE, capital=100_000, plan_filter={"from_cart": True})
    svc.repo.set_setting("cart", [{"k": "a", "group": "cross", "id": CHEAP_AT_HORDE, "q": 4, "max": 2000,
                                   "from": "horde", "to": "neutral"}])
    r = svc.cross_ah(HORDE, capital=100_000, plan_filter={"from_cart": True})
    assert len(calls) == 1 and r["plan_cart"]["used"] == 1            # the cart changed: only the plan ran again
    r["opportunities"][0]["explanation"].append("x")                   # callers can't change the stored copy
    assert "x" not in svc.cross_ah(HORDE, capital=100_000)["opportunities"][0]["explanation"]


def test_every_item_is_screened_not_a_slice_of_item_ids():
    """Many items listed at both houses with no gap; the one real flip has the highest id. The old
    alphabetical cap never got to it."""
    repo = SQLiteRepository()
    for f in ("horde", "neutral"):
        repo.upsert_market(canonical_market("us", "pvp", f))
    ing = IngestService(repo, clock=lambda: NOW)
    flat = {9_200_000 + i: 1000 for i in range(30)}
    TRIGGER = 9_299_999
    for d in range(6, -1, -1):
        ts = NOW - d * DAY_MS - H
        scan(ing, HORDE, ts, {**flat, TRIGGER: 2400}, f"h{d}")
        scan(ing, NEUTRAL, ts - H, {**flat, TRIGGER: 5200}, f"n{d}")
    svc = Services(repo, clock=lambda: NOW)
    svc.refresh_rollups(NOW - 10 * DAY_MS)
    r = svc.cross_ah(HORDE, limit_items=5)
    assert any(o["item_key"] == str(TRIGGER) and o["direction"] == "horde -> neutral" for o in r["opportunities"])
    assert r["evaluated"] < 31                     # same-price items are screened out without a full check


def test_screen_ignores_stray_cheap_listings_and_checks_the_biggest_flips_first():
    repo = SQLiteRepository()
    for f in ("horde", "neutral"):
        repo.upsert_market(canonical_market("us", "pvp", f))
    ing = IngestService(repo, clock=lambda: NOW)
    DECOY, SMALL, TRIGGER = 9_200_001, 9_200_002, 9_299_999

    def scan2(market, ts, prices, tag, stray=None):
        step = int(tag[1:]) % 2                    # yesterday's listings gone: demand evidence (GI-013)
        obs = [{"item_id": item, "quantity": qty, "unit_buyout": unit + i + step, "auction_ref": f"{tag}:{item}:{i}"}
               for item, (unit, qty) in prices.items() for i in range(3)]
        if stray:
            obs.append({"item_id": stray, "quantity": 1, "unit_buyout": 1, "auction_ref": f"{tag}:stray"})
        ing.import_bytes("addon", json.dumps({"observed_at": ts, "complete": True, "observations": obs}).encode(),
                         parser="json", market_id=market, scope="all")
    for d in range(6, -1, -1):
        ts = NOW - d * DAY_MS - H
        # DECOY: same price at both houses, plus a 1c listing at the horde house (old screen: a huge "gap")
        scan2(HORDE, ts, {DECOY: (1000, 20), SMALL: (1000, 1), TRIGGER: (2400, 40)}, f"h{d}", stray=DECOY if d else None)
        scan2(NEUTRAL, ts - H, {DECOY: (1000, 20), SMALL: (2600, 1), TRIGGER: (5200, 40)}, f"n{d}")
    svc = Services(repo, clock=lambda: NOW)
    svc.refresh_rollups(NOW - 10 * DAY_MS)
    from goldintel.market.history import epoch_day
    keys = svc._cross_candidates(HORDE, NEUTRAL, {str(DECOY), str(SMALL), str(TRIGGER)}, set(), 0.15, epoch_day(NOW), 10)
    assert keys[0] == str(TRIGGER) and str(DECOY) not in keys
    r = svc.cross_ah(HORDE, limit_items=1)
    assert [o["item_key"] for o in r["opportunities"]] == [str(TRIGGER)]


def test_rows_carry_the_shared_trust_fields():
    """Every Neutral/Faction row: quote/conf/age/basis/flags (market/quote.py), conf no higher than the row's own."""
    svc = build()
    opps = svc.cross_ah(HORDE)["opportunities"]
    assert opps
    for o in opps:
        assert all(k in o for k in ("quote", "conf", "age", "basis", "flags"))
        assert o["conf"] <= o["confidence"] and o["basis"] == "live" and o["age"] >= 0
