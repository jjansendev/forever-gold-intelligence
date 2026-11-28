"""Market signals: borrowed-strength (shrinkage) estimates, market impact, supply flow, shortage
watch and dips with a structural-decline filter. SYNTHETIC ids, prices and houses."""
import json
import math

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.market.demand import add_rows
from goldintel.market.history import DAY_MS, HistoryService, epoch_day
from goldintel.market.lifecycle import FIELDS
from goldintel.markets import canonical_market as cm

NOW = 1_795_000_000_000
H = 3_600_000
TODAY = epoch_day(NOW)
HERE = cm("us", "pvp", "horde")
OTHERS = [cm("us", "pvp", "alliance"), cm("us", "normal", "horde"), cm("us", "normal", "alliance"),
          cm("us", "rp", "horde")]
ITEM = 9_400_001


def _repo():
    repo = SQLiteRepository()
    for m in [HERE, *OTHERS]:
        repo.upsert_market(m)
    return repo


def _day(repo, market, key, day, value, units=20, snaps=4, listings=6):
    repo.save_price_daily({"market_id": market, "item_key": str(key), "day": day, "min_unit": value,
                           "p10_unit": value, "median_unit": value, "mean_unit": value, "max_unit": value,
                           "market_value": value, "units_listed": units, "listings": listings, "snapshots": snaps,
                           "outliers_removed": 0, "sources": "blizzard_api", "confidence": 0.8, "computed_at": NOW})


def _demand(repo, market, key, day, sold, hours=24):
    row = dict.fromkeys(FIELDS, 0)
    row.update(sales_est=float(sold), sales_lo=0, sales_hi=sold, partial=0, early=sold, events=max(1, sold),
               span_ms=hours * H, pairs=hours, rough_pairs=0, max_gap_ms=H, sold_value=sold * 100)
    add_rows(repo, market, day, "own", {str(key): [row[f] for f in FIELDS]}, replace=True)


# ── shrinkage ─────────────────────────────────────────────────────────────────
def test_price_shrinks_thin_item_towards_other_houses_and_flags_contradictions():
    from goldintel.market.shrinkage import Shrinker
    repo = _repo()
    for i, m in enumerate(OTHERS):
        for d in range(7):
            _day(repo, m.market_id, ITEM, TODAY - d, 100 + i * 5)
    _day(repo, HERE.market_id, ITEM, TODAY, 160, snaps=1, listings=1)          # one thin day here
    repo.commit()
    est = Shrinker(repo, HERE.market_id, NOW).price(str(ITEM), own_value=160)
    assert 100 < est["value"] < 160 and est["estimate"] is True
    assert est["weights"]["houses"] > 0.5 and not est["contradiction"]
    assert est["sources"]["houses"]["houses"] == 4 and "4 other house(s)" in est["basis"]
    far = Shrinker(repo, HERE.market_id, NOW).price(str(ITEM), own_value=5000)
    assert far["contradiction"] and far["ratio_own_to_prior"] > 30
    # no evidence anywhere: no number, honestly
    none = Shrinker(repo, HERE.market_id, NOW).price("9400999")
    assert none["value"] is None and none["prior"] is None


def test_price_borrows_from_similar_items_when_no_other_house_has_it():
    from goldintel.market.shrinkage import Shrinker
    repo = _repo()
    for k in range(8):                                   # 8 peers: same class/subclass/quality/level band
        iid = 9_400_100 + k
        repo.conn.execute("INSERT INTO item (item_id, name, quality, item_level, class_id, subclass_id, source, updated_at) "
                          "VALUES (?,?,?,?,?,?,?,?)", (iid, f"peer{k}", 2, 42, 4, 2, "test", NOW))
        for d in range(5):
            _day(repo, HERE.market_id, iid, TODAY - d, 1000 + 50 * k)
    repo.conn.execute("INSERT INTO item (item_id, name, quality, item_level, class_id, subclass_id, source, updated_at) "
                      "VALUES (?,?,?,?,?,?,?,?)", (ITEM, "new", 2, 45, 4, 2, "test", NOW))
    _day(repo, HERE.market_id, ITEM, TODAY, 3000, snaps=1, listings=1)
    repo.commit()
    est = Shrinker(repo, HERE.market_id, NOW).price(str(ITEM), own_value=3000)
    assert est["sources"]["peers"]["items"] == 8 and "similar items" in est["basis"]
    assert est["value"] < 3000 and est["weights"]["peers"] > 0


def test_demand_shrinks_towards_other_houses_scaled_by_house_size():
    from goldintel.market.shrinkage import Shrinker
    repo = _repo()
    big = 9_400_500
    for m, size in [(HERE, 100), *[(o, 200) for o in OTHERS]]:
        for d in range(3):
            _demand(repo, m.market_id, big, TODAY - d, size)            # house size: a filler item
    for o in OTHERS:
        for d in range(3):
            _demand(repo, o.market_id, ITEM, TODAY - d, 20)             # 20/day on houses twice our size
    repo.commit()
    est = Shrinker(repo, HERE.market_id, NOW).demand(str(ITEM))
    assert est["own"]["units_per_day"] is None
    assert est["prior"]["houses"] == 4 and 8 <= est["prior"]["units_per_day"] <= 12   # 20 x (100+...)/(200+...)
    assert est["lo80"] < est["units_per_day"] < est["hi80"] and est["weight_own"] == 0
    assert "scaled by house size" in est["basis"]
    # with a solid own estimate here, own data dominates
    for d in range(3):
        _demand(repo, HERE.market_id, ITEM, TODAY - d, 40)
    repo.commit()
    est2 = Shrinker(repo, HERE.market_id, NOW).demand(str(ITEM))
    assert est2["weight_own"] > 0.5 and est2["units_per_day"] > est["units_per_day"]
    assert est2["n_eff_events"] > est["n_eff_events"]


# ── market impact ─────────────────────────────────────────────────────────────
def test_impact_square_root_law_and_default_calibration():
    from goldintel.market import impact
    assert impact.discount(0.3, 25, 100, 1) == 0.15                           # 0.3 * sqrt(0.25)
    assert impact.discount(0.3, 100, 100, 4) == 0.15                          # same share over 4 days
    assert impact.discount(0.3, 10_000, 1, 1) == impact.MAX_DISCOUNT
    assert impact.discount(0.3, 5, None) is None
    m = impact.calibrate(_repo(), HERE.market_id, NOW)
    assert m["source"] == "default" and m["k"] == impact.DEFAULT_K and "default" in m["basis"]
    ln = impact.line(100, 25, m, 100, 1)
    assert ln["pct"] == 0.15 and ln["cost"] == 375


def test_budget_plan_charges_impact_per_line():
    from goldintel.crafting.budget import plan
    repo = _repo()
    ranked = [{"recipe_id": 1, "name": "Widget", "profession": "Engineering", "complete": True, "profit": 500,
               "material_cost": 100, "roi": 5.0, "outputs": [{"item_id": ITEM, "expected_qty": 1, "net": 600}],
               "reagents": [{"item_id": 9_400_002, "quantity": 1, "method": "vendor", "unit_cost": 100}],
               "liquidity_units_per_day": 10, "demand_sizing": 10, "demand_trust": "good", "checks": []}]
    base = plan(repo, None, HERE.market_id, NOW, ranked, 100_000, sell_days=3)
    model = {"k": 0.5, "source": "default", "basis": "test"}
    imp = plan(repo, None, HERE.market_id, NOW, ranked, 100_000, sell_days=3, impact=model)
    c0, c1 = base["crafts"][0], imp["crafts"][0]
    assert c1["impact"]["pct"] > 0 and c1["impact"]["cost"] > 0
    assert c1["profit"] == c1["profit_before_impact"] - c1["impact"]["cost"] < c0["profit"]
    assert imp["impact_cost"] == c1["impact"]["cost"]
    # a steep model stops crafting where the next one wouldn't pay after impact (before demand caps it)
    deep = [{**ranked[0], "liquidity_units_per_day": 40, "demand_sizing": 40,
             "reagents": [{**ranked[0]["reagents"][0], "unit_cost": 400}]}]
    flat = plan(repo, None, HERE.market_id, NOW, deep, 100_000, sell_days=3)
    steep = plan(repo, None, HERE.market_id, NOW, deep, 100_000, sell_days=3, impact={**model, "k": 0.9})
    assert flat["crafts"][0]["crafts"] == 30 and 5 < steep["crafts"][0]["crafts"] < 30


def test_budget_uses_shrunk_price_and_borrowed_demand():
    from goldintel.crafting.budget import plan
    repo = _repo()
    r = {"recipe_id": 1, "name": "Widget", "profession": "Engineering", "complete": True, "profit": 500,
         "material_cost": 100, "roi": 5.0, "outputs": [{"item_id": ITEM, "expected_qty": 1, "net": 600}],
         "reagents": [{"item_id": 9_400_002, "quantity": 1, "method": "vendor", "unit_cost": 100}],
         "liquidity_units_per_day": None, "demand_sizing": None, "demand_trust": None,
         "checks": [{"code": "shrunk_price", "level": "warn", "value_factor": 0.5, "detail": "x"}],
         "demand_shrunk": {"units_per_day": 8.0, "lo80": 4.0, "prior": {"units_per_day": 8}}}
    p = plan(repo, None, HERE.market_id, NOW, [r], 100_000, sell_days=3)
    c = p["crafts"][0]
    assert c["value_factor"] == 0.5 and c["net"] == 300 * c["crafts"]
    assert c["crafts"] == 3 and c["capped_by"] == "demand (borrowed from other houses)"   # 4 x 0.25 x 3
    assert c["demand_from_other_houses"] is True


def test_safeguards_shrink_thin_prices_instead_of_blocking():
    """A 1-day-old item here, a bit above 4 other houses: no longer 'unverified' — shrunk and warned."""
    from goldintel.services import Services
    from goldintel.market.analysis import invalidate
    repo = _repo()
    ing = IngestService(repo, clock=lambda: NOW)
    MAT = 9_400_003
    for i, m in enumerate(OTHERS):
        for d in range(6, -1, -1):
            ing.import_bytes("addon", json.dumps({"observed_at": NOW - d * DAY_MS - H, "complete": True, "observations": [
                {"item_id": ITEM, "quantity": 2, "unit_buyout": 1000 + 20 * i, "auction_ref": f"{m.market_id}{d}:{k}"}
                for k in range(6)]}).encode(), parser="json", market_id=m.market_id, scope="all")
    ing.import_bytes("addon", json.dumps({"observed_at": NOW - H // 2, "complete": True, "observations": [
        {"item_id": MAT, "quantity": 50, "unit_buyout": 100, "auction_ref": "m1"},
        {"item_id": ITEM, "quantity": 1, "unit_buyout": 2400, "auction_ref": "i1"}]}).encode(),   # 2.3x elsewhere
        parser="json", market_id=HERE.market_id, scope="all")
    pid = repo.profession_id("Engineering")
    repo.upsert_recipe(recipe_id=7, name="Gizmo", profession_id=pid, reagents=[(MAT, 2)], outputs=[(ITEM, 1, 1)],
                       source="test", verification="confirmed")
    svc = Services(repo, clock=lambda: NOW)
    svc.refresh_rollups(NOW - 10 * DAY_MS)
    invalidate()
    res = svc.crafting(HERE.market_id, budget=50_000, sell_days=3)
    row = next(x for x in res["all"] if x["name"] == "Gizmo")
    assert not [c for c in row["checks"] if c["level"] == "block"]
    chk = next(c for c in row["checks"] if c["code"] == "shrunk_price")
    assert chk["level"] == "warn" and 0.4 < chk["value_factor"] < 0.9 and chk["shrink"]["estimate"]
    craft = next(c for c in res["budget_plan"]["crafts"] if c["name"] == "Gizmo")
    assert craft["value_factor"] == chk["value_factor"]


# ── supply flow ───────────────────────────────────────────────────────────────
def test_flow_classify_new_postings_dumps_and_removals():
    from goldintel.market.flow import COLS, classify
    before = {"a:10": ("1", 5, 100), "a:11": ("1", 5, 110), "a:12": ("1", 10, 120)}
    after = {"a:10": ("1", 2, 100),                       # 3 bought out of the stack
             "a:12": ("1", 10, 120),
             "a:20": ("1", 20, 90), "a:21": ("1", 4, 130)}   # new: 20 under the old floor, 4 above
    r = dict(zip(COLS, classify(before, after)["1"]))
    assert (r["new_units"], r["new_auctions"], r["new_low_units"]) == (24, 2, 20)
    assert (r["gone_units"], r["partial_units"], r["listed_before"], r["listed_after"]) == (5, 3, 20, 36)


def _bz(ing, t, auctions, scope="commodities"):
    ing.import_bytes("blizzard_api", json.dumps({"auctions": [
        {"id": i, "item": {"id": item}, "quantity": q, "unit_price": u, "time_left": "VERY_LONG"}
        for i, item, q, u in auctions]}).encode(), market_id=HERE.market_id, observed_at=t, scope=scope)


def test_flow_recorded_at_import_flags_dump_and_api():
    from goldintel.market.flow import item_flow, summary
    repo = _repo()
    ing = IngestService(repo, clock=lambda: NOW)
    t0 = NOW - 3 * H
    _bz(ing, t0, [(1, ITEM, 10, 100), (2, ITEM, 10, 100)])
    _bz(ing, t0 + H, [(1, ITEM, 10, 100), (2, ITEM, 10, 100), (3, ITEM, 10, 100)])
    _bz(ing, t0 + 2 * H, [(1, ITEM, 10, 100), (2, ITEM, 10, 100), (3, ITEM, 10, 100), (4, ITEM, 40, 80)])   # dump
    f = item_flow(repo, HERE.market_id, str(ITEM), NOW)
    assert f["pairs"] == 2 and "dump" in f["flags"] and "supply building" in f["flags"]
    assert f["listed_first"] == 20 and f["listed_now"] == 70 and f["estimate"] and "2 snapshot pair(s)" in f["basis"]
    s = summary(repo, HERE.market_id, NOW, flag="dump")
    assert [x["item_key"] for x in s["items"]] == [str(ITEM)] and s["counts"]["dump"] == 1
    assert summary(repo, HERE.market_id, NOW, flag="draining")["items"] == []


# ── shortage watch ────────────────────────────────────────────────────────────
def test_shortage_watch_snapshot_mode():
    from goldintel.market.watch import shortage
    repo = _repo()
    ing = IngestService(repo, clock=lambda: NOW)
    OK = 9_400_010
    for j in range(4):                                     # 4 snapshots: ITEM drops from 50 to 5 in the last
        q = 5 if j == 3 else 50
        _bz(ing, NOW - (4 - j) * H, [(100 * j + 1, ITEM, q, 100), (100 * j + 2, OK, 50, 100)])
    for d in range(3):
        _demand(repo, HERE.market_id, ITEM, TODAY - d, 30)
        _demand(repo, HERE.market_id, OK, TODAY - d, 30)
    repo.commit()
    HistoryService(repo)
    s = shortage(repo, HistoryService(repo), HERE.market_id, NOW)
    keys = [x["item_key"] for x in s["items"]]
    assert keys == [str(ITEM)]
    x = s["items"][0]
    assert x["listed_now"] == 5 and x["typical_listed"] == 50 and x["ratio"] == 0.1 and x["estimate"]
    assert x["days_of_cover"] < 1 and s["mode"] == "snapshots" and "3 earlier snapshot(s)" in s["basis"]
    assert "houses used: this one" in s["basis"]


def test_shortage_needs_a_baseline():
    from goldintel.market.watch import shortage
    repo = _repo()
    _bz(IngestService(repo, clock=lambda: NOW), NOW - H, [(1, ITEM, 5, 100)])
    s = shortage(repo, HistoryService(repo), HERE.market_id, NOW)
    assert s["items"] == [] and s["basis"].startswith("no data")


# ── dips ──────────────────────────────────────────────────────────────────────
def test_dips_and_structural_decline_filter():
    from goldintel.market.watch import dips
    repo = _repo()
    STEADY, FALLING = 9_400_020, 9_400_021
    for d in range(20, 0, -1):
        _day(repo, HERE.market_id, STEADY, TODAY - d, 1000 + (d % 3) * 10, units=20)
        _day(repo, HERE.market_id, FALLING, TODAY - d, round(1000 * math.exp(-0.03 * (20 - d))) + (d % 2) * 5, units=20)
    _day(repo, HERE.market_id, STEADY, TODAY, 700, units=60)              # dumped: 3x the usual supply
    _day(repo, HERE.market_id, FALLING, TODAY, 350, units=20)
    repo.commit()
    h = HistoryService(repo)
    out = dips(repo, h, HERE.market_id, NOW, cut=0.05)
    assert [x["item_key"] for x in out["items"]] == [str(STEADY)]
    s = out["items"][0]
    assert s["z"] < -1.5 and s["supply_vs_usual"] == 3.0 and s["rebound_margin_after_cut"] > 0.3 and s["estimate"]
    assert out["excluded_declining"] == 1 and out["declining"][0]["item_key"] == str(FALLING)
    assert "30 days" in out["declining"][0]["decline_why"][0]
    both = dips(repo, h, HERE.market_id, NOW, include_declining=True)
    assert {x["item_key"] for x in both["items"]} == {str(STEADY), str(FALLING)}


def test_dips_need_history():
    from goldintel.market.watch import dips
    repo = _repo()
    _day(repo, HERE.market_id, ITEM, TODAY, 100)
    repo.commit()
    out = dips(repo, HistoryService(repo), HERE.market_id, NOW)
    assert out["items"] == [] and "needs 5+ days" in out["basis"]


# ── flips and API ─────────────────────────────────────────────────────────────
def test_api_routes(tmp_path):
    import pytest
    from goldintel.api.server import App, ApiError
    db = str(tmp_path / "s.db")
    repo = SQLiteRepository(db)
    repo.upsert_market(HERE)
    ing = IngestService(repo, clock=lambda: NOW)
    _bz(ing, NOW - 2 * H, [(1, ITEM, 10, 100)])
    _bz(ing, NOW - H, [(1, ITEM, 10, 100), (2, ITEM, 10, 90)])
    repo.close()
    app = App(db, clock=lambda: NOW)
    q = {"market": HERE.market_id}
    assert "items" in app.dispatch("GET", "/api/signals/shortage", q, b"")
    assert app.dispatch("GET", "/api/signals/flow", q, b"")["items"][0]["item_key"] == str(ITEM)
    assert "basis" in app.dispatch("GET", "/api/signals/dips", {**q, "declining": "1"}, b"")
    d = app.dispatch("GET", f"/api/items/{ITEM}/signals", q, b"")
    assert set(d) == {"flow", "price", "demand", "impact"} and d["flow"]["pairs"] == 1
    with pytest.raises(ApiError):
        app.dispatch("GET", "/api/signals/flow", {**q, "flag": "nope"}, b"")


def test_flip_sizing_accounts_for_impact():
    from test_engines import FM, H as EH, MKT, ORE, _flip_market, mk as _mk  # noqa: F401 - reuse the fixture builder
    from goldintel.flipping.engine import STRATEGIES, evaluate_flip
    from goldintel.market.analysis import analyse_item
    m = _mk.__wrapped__() if hasattr(_mk, "__wrapped__") else None
    if m is None:
        import pytest
        pytest.skip("fixture builder not importable")
    now = _flip_market(m)
    a = analyse_item(m.repo, m.h, MKT, str(ORE), now + EH)
    a.demand = {**a.demand, "units_per_day": 10.0, "sizing_per_day": 10.0}
    base, _ = evaluate_flip(m.repo, a, STRATEGIES["aggressive"], house_type="faction", fee_model=FM)
    opp, why = evaluate_flip(m.repo, a, STRATEGIES["aggressive"], house_type="faction", fee_model=FM,
                             impact={"k": 0.6, "source": "default"})
    assert opp is not None, why
    assert opp.impact_pct > 0 and opp.impact_cost > 0 and "Market impact" in " ".join(opp.explanation)
    assert opp.units_available <= base.units_available
    assert opp.expected_net_profit < base.expected_net_profit
