"""Roadmap gaps closed: market impact in Neutral/Faction flips (#7), expected deposit cost in profit
(#4), shrunk prices on the Crafting page (#6). All ids, prices and houses are SYNTHETIC."""
import json
import math

import pytest

from goldintel.db.repository import SQLiteRepository
from goldintel.market import expiry
from goldintel.market.expiry import DepositRisk, apply, cheaper_units, expected_expiries, expected_sold_fraction

NOW = 1_795_000_000_000
H = 3_600_000
M = "forever.us.pvp.horde"
ITEM = 2589


def _deposits(repo, sv=b'["2589:10:2:horde"] = "70,paid,1795000100"'):
    from goldintel.companion.importer import import_export
    import_export(repo, b'GoldIntelDB = { ["schema"] = 1, ["deposits"] = { ' + sv + b' } }')


def _track(repo, market, item, sold, expired, start=1):
    for i in range(sold + expired):
        repo.conn.execute(
            "INSERT INTO own_auction_track (auction_id, character_id, house, market_id, item_id, quantity, buyout, "
            "first_seen, last_seen, outcome, outcome_source, outcome_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (start + i, 1, "h", market, item, 1, 100, NOW - 2 * 86_400_000, NOW - 86_400_000,
             "sold" if i < sold else "expired", "mail", NOW - 86_400_000, NOW))


DEMAND = {"units_per_day": 4.0, "sizing_per_day": 2.0, "share": 0.25}


# ── #4 expected deposit cost ───────────────────────────────────────────────────
def test_formulas():
    assert expected_sold_fraction(0.5, 1) == pytest.approx(1 - math.exp(-0.5))
    assert expected_sold_fraction(0, 5) == 0 and expected_sold_fraction(1e6, 3) == 1.0
    # E[min(2, X)] / 2 for X ~ Poisson(1): (P(X>0) + P(X>1)) / 2
    e = math.exp(-1)
    assert expected_sold_fraction(1, 2) == pytest.approx(((1 - e) + (1 - 2 * e)) / 2)
    assert expected_expiries(0.5, 3) == pytest.approx(0.5 + 0.25 + 0.125)      # sum (1-p)^k, k=1..3
    assert expected_expiries(0.0, 3) == 3 and expected_expiries(1.0, 3) == 0
    assert expected_expiries(0.2, 100) == pytest.approx(0.8 / 0.2, rel=1e-6)    # uncapped -> (1-p)/p
    assert expected_expiries(0.2, 3) <= min(0.8 / 0.2, 3)
    from goldintel.market.analysis import Listing
    ls = [Listing(90, 5, 1), Listing(100, 3, 1), Listing(120, 2, 1)]
    assert cheaper_units(ls, 110) == 8 and cheaper_units(ls, 110, exclude_units=5) == 3 and cheaper_units(ls, 50) == 0


def test_learned_deposit_with_formula_probability():
    repo = SQLiteRepository()
    _deposits(repo)
    est = DepositRisk(repo, NOW).assess(M, ITEM, 1, DEMAND, cheaper=0)
    # share x V x T, T = the posting default's listing (code 2 = 8 h, assumed table: GI-015), nothing cheaper
    p = 1 - math.exp(-0.25 * 2.0 * 8 / 24)
    assert est["duration"] == {"code": 2, "hours": 8, "source": "assumed", "label": est["duration"]["label"]}
    assert est["known"] and est["p_source"] == "formula" and est["p"] == pytest.approx(p, abs=1e-4)
    assert est["deposit"] == 7 and est["deposit_source"] == "learned"
    assert est["cost"] == round(7 * expected_expiries(round(p, 4), 3))
    assert "learned" in est["basis"] and "expiries" in est["basis"] and est["estimate"]
    # units listed cheaper take the buyers first: lower p, more expected expiries
    queued = DepositRisk(repo, NOW).assess(M, ITEM, 1, DEMAND, cheaper=1)
    assert queued["p"] < est["p"] and queued["expiries"] > est["expiries"]
    # a posting rule that stops after 1 expiry caps the cost at one deposit
    repo.set_setting("post.rules", {"default": {"max_expires": 1}})
    capped = DepositRisk(repo, NOW).assess(M, ITEM, 10, {"units_per_day": 0.01, "sizing_per_day": 0.0}, 0)
    assert capped["p"] == 0 and capped["expiries"] == 1 and capped["cost"] == 70


def test_measured_outcomes_replace_the_formula_from_the_threshold():
    repo = SQLiteRepository()
    _deposits(repo)
    _track(repo, M, ITEM, 3, expiry.MIN_OUTCOMES - 4)          # one short of the threshold
    below = DepositRisk(repo, NOW).assess(M, ITEM, 1, DEMAND)
    assert below["p_source"] == "formula" and f"{expiry.MIN_OUTCOMES} needed" in below["p_basis"]
    _track(repo, M, ITEM, 1, 0, start=500)                     # 4 sold, 6 expired
    est = DepositRisk(repo, NOW).assess(M, ITEM, 1, DEMAND)
    assert est["p_source"] == "your auctions" and est["p"] == 0.4
    assert est["cost"] == round(7 * expected_expiries(0.4, 3)) and "4 of your 10 auctions" in est["basis"]
    # measured outcomes work even without a demand estimate
    assert DepositRisk(repo, NOW).assess(M, ITEM, 1, None)["known"]


def test_fallbacks_are_labelled_and_nothing_is_invented():
    from goldintel.fees import FeeModel
    repo = SQLiteRepository()
    none = DepositRisk(repo, NOW).assess(M, ITEM, 5, DEMAND)
    assert not none["known"] and none["cost"] == 0 and "deposit not known" in none["basis"]
    assert not DepositRisk(repo, NOW).assess(M, ITEM, 5, None)["known"]
    # sale mail with a deposit at this house
    repo.conn.execute("INSERT INTO character (character_id, name, region) VALUES (1, 'Testchar', 'us')")
    repo.conn.execute("INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, quantity, gross, "
                      "deposit, fingerprint) VALUES (1, 'sale', ?, ?, ?, 4, 400, 20, 'f1')", (NOW - H, M, ITEM))
    mail = DepositRisk(repo, NOW).assess(M, ITEM, 8, DEMAND)
    assert mail["known"] and mail["deposit"] == 40 and mail["deposit_source"] == "mail" and "sale mail" in mail["basis"]
    # no configured formula any more (GB-144, decision 7): a vendor price alone gives no deposit
    repo.conn.execute("INSERT INTO item (item_id, vendor_sell, source, updated_at) VALUES (777, 100, 'test', 0)")
    f = DepositRisk(repo, NOW, FeeModel()).assess(M, 777, 2, DEMAND)
    assert not f["known"] and f["deposit_source"] is None and "deposit not known" in f["basis"]


def test_apply_takes_it_off_the_profit_and_swaps_the_caveat():
    repo = SQLiteRepository()
    _deposits(repo)
    est = DepositRisk(repo, NOW).assess(M, ITEM, 10, DEMAND)
    row = {"profit": 1000, "cost": 500, "roi": 2.0, "explanation": [], "assumptions": ["deposit excluded (formula unverified)"]}
    apply(row, est, profit_key="profit", cost_key="cost")
    assert row["profit"] == 1000 - est["cost"] and row["profit_before_deposit"] == 1000 and est["cost"] > 0
    assert row["roi"] == round(row["profit"] / 500, 4) and row["deposit_risk"] is est
    assert row["assumptions"][0].startswith("deposit counted") and "Expected deposit cost" in row["explanation"][0]
    unknown = {"profit": 1000, "assumptions": ["deposit excluded (formula unverified)"]}
    apply(unknown, DepositRisk(repo, NOW).assess(M, 9999, 1, DEMAND), profit_key="profit")
    assert unknown["profit"] == 1000 and "deposit not known" in unknown["assumptions"][0]


# ── #7 market impact in Neutral/Faction ────────────────────────────────────────
def _cross_with_demand():
    from test_cross_ah import CHEAP_AT_NEUTRAL, HORDE, build
    from goldintel.ingest.service import IngestService
    svc = build()
    ing = IngestService(svc.repo, clock=lambda: NOW)
    for ts, n, tag in ((NOW - 7 * H, 3, "c1"), (NOW - H // 2, 1, "c2")):
        obs = [{"item_id": CHEAP_AT_NEUTRAL, "quantity": 20, "unit_buyout": 3000 + i, "auction_ref": f"{tag}:{i}"}
               for i in range(n)]
        ing.import_bytes("addon", json.dumps({"observed_at": ts, "complete": True, "observations": obs},
                                             sort_keys=True).encode(), parser="json", market_id=HORDE, scope="all")
    svc.refresh_rollups(NOW - 10 * 86_400_000)
    return svc, HORDE, str(CHEAP_AT_NEUTRAL)


def _clear_memo():
    from goldintel import services
    services._CROSS_MEMO.clear()


def test_cross_ah_applies_destination_impact(monkeypatch):
    from goldintel.flipping import crossah
    from goldintel.market import impact
    monkeypatch.setattr(crossah, "SELL_HORIZON_DAYS", 20)      # room for more than one unit in the fixture
    svc, horde, key = _cross_with_demand()
    _clear_memo()
    r = svc.cross_ah(horde)
    o = next(x for x in r["opportunities"] if x["item_key"] == key and x["direction"] == "neutral -> horde")
    assert o["impact_pct"] is not None and o["impact"]["k"] == r["pairs"][0]["impact_models"]["faction"]["k"]
    gross = round(o["sell_unit"] * o["units"] * (1 - o["impact_pct"]))
    assert abs(o["profit_before_deposit"] - (gross - o["cut_total"] - o["cost"])) <= 2   # pct shown rounded
    assert abs(o["impact_cost"] - o["sell_unit"] * o["units"] * o["impact_pct"]) <= 2 and "Market impact" in " ".join(o["explanation"])
    base_units = o["units"]
    # a steep book at the destination: fewer units are worth selling, cut back to the most profitable size
    monkeypatch.setattr(impact, "calibrate", lambda repo, m, now, demand=None: {"k": 1.95, "source": "listing depth",
                                                                                "items": 30, "basis": "test"})
    _clear_memo()
    r2 = svc.cross_ah(horde, capital=10_000_000)
    o2 = next(x for x in r2["opportunities"] if x["item_key"] == key and x["direction"] == "neutral -> horde")
    assert base_units > 2 and o2["units"] < base_units and o2["limited_by"] == "impact"
    assert any("Cut back" in e for e in o2["explanation"])
    row = next(x for x in r2["plan"]["rows"] if x["item_key"] == key)
    assert row["units"] <= o2["impact"]["units_best"] and row["impact_pct"] is not None and row["impact_cost"] > 0


def test_cross_ah_subtracts_expected_deposit_cost():
    svc, horde, key = _cross_with_demand()
    _deposits(svc.repo, f'["{key}:20:2:horde"] = "400,paid,1795000100"'.encode())
    _clear_memo()
    r = svc.cross_ah(horde, capital=10_000_000)
    o = next(x for x in r["opportunities"] if x["item_key"] == key and x["direction"] == "neutral -> horde")
    d = o["deposit_risk"]
    assert d["known"] and d["deposit"] == 20 * o["units"] and d["p_source"] == "formula"
    assert o["profit"] == o["profit_before_deposit"] - d["cost"] and d["cost"] > 0
    row = next(x for x in r["plan"]["rows"] if x["item_key"] == key)
    assert row["deposit_risk"]["known"] and row["profit"] == row["profit_before_deposit"] - row["deposit_risk"]["cost"]
    assert r["plan"]["profit"] == sum(x["profit"] for x in r["plan"]["rows"])
    # the deposit learned at the Horde house says nothing about the Neutral one
    assert not DepositRisk(svc.repo, NOW).assess("forever.us.pvp.neutral", int(key), 1, DEMAND)["known"]


def test_my_auctions_counts_expected_deposit_cost():
    repo = SQLiteRepository()
    from goldintel.markets import canonical_market
    from goldintel.services import Services
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    _deposits(repo)
    repo.conn.execute("INSERT INTO character (character_id, name, region) VALUES (1, 'Testchar', 'us')")
    cols = {r["name"] for r in repo.query("PRAGMA table_info(own_auction)")}
    row = {"character_id": 1, "house": "h", "market_id": M, "item_id": ITEM, "quantity": 10, "buyout": 1000,
           "status": 0, "time_left_s": 3600, "seen_at": NOW - H, "auction_id": 1}
    row = {k: v for k, v in row.items() if k in cols}
    repo.conn.execute(f"INSERT INTO own_auction ({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))
    _track(repo, M, ITEM, 2, 8, start=100)                       # you sold 2 of 10: p 0.2
    out = Services(repo, clock=lambda: NOW).my_auctions()
    a = out["auctions"][0]
    assert a["deposit_risk"]["known"] and a["deposit_risk"]["p"] == 0.2
    assert a["deposit_risk"]["cost"] == round(70 * expected_expiries(0.2, 3)) == out["deposit_cost"]


# ── #6 shrunk prices on the Crafting page ─────────────────────────────────────
def test_crafting_page_and_budget_agree_on_the_shrunk_price():
    from test_signals import HERE, OTHERS, _repo
    from goldintel.ingest.service import IngestService
    from goldintel.market.analysis import invalidate
    from goldintel.services import Services
    from goldintel.market.history import DAY_MS
    item, mat = 9_400_001, 9_400_003
    repo = _repo()
    ing = IngestService(repo, clock=lambda: NOW)
    for i, m in enumerate(OTHERS):
        for d in range(6, -1, -1):
            ing.import_bytes("addon", json.dumps({"observed_at": NOW - d * DAY_MS - H, "complete": True, "observations": [
                {"item_id": item, "quantity": 2, "unit_buyout": 1000 + 20 * i, "auction_ref": f"{m.market_id}{d}:{k}"}
                for k in range(6)]}).encode(), parser="json", market_id=m.market_id, scope="all")
    ing.import_bytes("addon", json.dumps({"observed_at": NOW - H // 2, "complete": True, "observations": [
        {"item_id": mat, "quantity": 50, "unit_buyout": 100, "auction_ref": "m1"},
        {"item_id": item, "quantity": 1, "unit_buyout": 2400, "auction_ref": "i1"}]}).encode(),
        parser="json", market_id=HERE.market_id, scope="all")
    pid = repo.profession_id("Engineering")
    repo.upsert_recipe(recipe_id=7, name="Gizmo", profession_id=pid, reagents=[(mat, 2)], outputs=[(item, 1, 1)],
                       source="test", verification="confirmed")
    svc = Services(repo, clock=lambda: NOW)
    svc.refresh_rollups(NOW - 10 * DAY_MS)
    invalidate()
    res = svc.crafting(HERE.market_id, budget=50_000, sell_days=3)
    row = next(x for x in res["all"] if x["name"] == "Gizmo")
    sh, out = row["shrink"], row["outputs"][0]
    chk = next(c for c in row["checks"] if c["code"] == "shrunk_price")
    assert sh and sh["raw_unit_value"] == 2400 and out["raw_unit_value"] == 2400
    assert out["unit_value"] == sh["unit_value"] == chk["shrink"]["value"] < 2400 and sh["n_eff_days"] > 0
    assert row["profit"] == out["net"] - row["material_cost"] < sh["raw_profit"]
    assert "shrunk price" in row["explain"] and "2400c" in row["explain"]
    craft = next(c for c in res["budget_plan"]["crafts"] if c["name"] == "Gizmo")
    # same price on both pages: the budget's profit per craft (before impact) is the page's profit
    assert craft["net"] == out["net"] * craft["crafts"]
    assert craft["profit_before_impact"] == row["profit"] * craft["crafts"]


def test_good_own_history_is_not_shrunk():
    from test_signals import HERE, OTHERS, _day, _repo
    from goldintel.market.shrinkage import Shrinker
    from goldintel.market.history import epoch_day
    repo = _repo()
    today = epoch_day(NOW)
    for i, m in enumerate(OTHERS):
        for d in range(14):
            _day(repo, m.market_id, 9_400_001, today - d, 1000 + 20 * i)
    for d in range(14):
        _day(repo, HERE.market_id, 9_400_001, today - d, 1300)
    repo.commit()
    est = Shrinker(repo, HERE.market_id, NOW).price("9400001", own_value=1300)
    assert est["weights"]["own"] > 0.9                   # 14 days here: the house's own price dominates
    # and the Crafting page only shrinks under safeguards.TRUST_OWN_DAYS days of history
    from goldintel.crafting.safeguards import TRUST_OWN_DAYS
    assert TRUST_OWN_DAYS <= 14


def test_flips_subtract_expected_deposit_cost(monkeypatch):
    from test_engines import DAY_MS, MKT, ORE, T0, Market
    import goldintel.services.flips as S          # Services.flips lives in services/flips.py (GI-057)
    real = S.analyse_item

    def with_demand(*a, **k):                                    # demand evidence (GI-013 requires it)
        r = real(*a, **k)
        r.demand = {**r.demand, "units_per_day": 12.0, "sizing_per_day": 10.0, "method": "test"}
        return r
    monkeypatch.setattr(S, "analyse_item", with_demand)
    from goldintel.market.history import epoch_day
    from goldintel.services import Services
    mk = Market()
    ids = None
    for d in range(5):          # MIN_MEDIAN_DAYS (GB-001, decision 1)
        ids = mk.snap(T0 + d * DAY_MS, ORE, 1000, n=10)
        mk.h.rollup_day(MKT, str(ORE), epoch_day(T0) + d)
    now = T0 + 5 * DAY_MS
    cheap = [{"id": 90000 + i, "item": {"id": ORE}, "quantity": 20, "unit_price": 600, "time_left": "VERY_LONG"} for i in range(3)]
    rest = [{"id": a, "item": {"id": ORE}, "quantity": 20, "unit_price": 1000, "time_left": "VERY_LONG"} for a in ids[3:]]
    mk.svc.import_bytes("blizzard_api", json.dumps({"auctions": cheap + rest}).encode(), market_id=MKT,
                        observed_at=now, scope="commodities")
    _deposits(mk.repo, f'["{ORE}:20:2:horde"] = "200,paid,1795000100"'.encode())
    _track(mk.repo, MKT, ORE, 5, 5)                              # p 0.5 from your own auctions
    svc = Services(mk.repo, clock=lambda: now + H)
    o = svc.flips(MKT, "aggressive", short_history=True)["opportunities"][0]
    d = o["deposit_risk"]
    assert d["known"] and d["p"] == 0.5 and d["deposit"] == 10 * o["units_available"]
    assert d["cost"] == round(d["deposit"] * expected_expiries(0.5, 3))
    assert o["expected_net_profit"] == o["expected_net_profit_before_deposit"] - d["cost"]
    st = o["sell_through"]                                       # p 0.5 a listing over 14 days of 8 h listings
    assert st["source"] == "your auctions" and st["sold_share"] == round(1 - 0.5 ** 42, 4)
    assert o["expected_net_profit_before_deposit"] == o["expected_net_profit_if_all_sell"] - st["lost"]
    assert o["roi"] == round(o["expected_net_profit"] / o["acquisition_cost"], 4)
    assert any(a.startswith("deposit counted") for a in o["assumptions"])
    # the capital planner still takes these rows (extra keys are ignored)
    from goldintel.flipping.engine import CapitalRules
    assert "allocations" in svc.capital_plan(MKT, "aggressive", CapitalRules(bankroll=10_000_000, reserve=0))


def test_shuffles_subtract_expected_deposit_cost():
    from test_shuffles import DUST, MKT, ORE, build, find
    svc = build()
    before = find(svc.shuffles(MKT), ORE)
    _deposits(svc.repo, f'["{DUST}:1:2:horde"] = "30,paid,1795000100"'.encode())
    _track(svc.repo, MKT, DUST, 2, 8)                            # p 0.2
    s = find(svc.shuffles(MKT), ORE)
    d = s["deposit_risk"]
    line = next(x for x in d["lines"] if x["item"] == DUST)
    assert d["known"] and line["p"] == 0.2 and d["cost"] > 0
    assert s["profit_per_run"] == round(before["profit_per_run"] - d["cost"], 1)
