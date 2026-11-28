"""The user's trust scenarios (audit trust.md §3) as permanent regression tests across every surface:

  MAT has 10 days of history at 5s (2 addon full scans a day). Recipe Widget: 2 MAT -> 1 OUT, OUT ~30s.
  At 5s a craft makes ~+18.5s; at 15s it loses ~1.5s.
    baseline    today still 5s (the recommendation must still be made: no regression)
    fresh       a deep scan at 15s, 30 min old
    stale       the last scan was 14 h ago, at 15s, nothing newer          (GI-002)
    thin_spike  today only 2 listings of 1 unit each, at 30s (6x)          (GI-003)
  plus the reverse case (history 15s, the market now 5s: a falling market) and a falling OUTPUT.

No surface may recommend buying MAT at 5s when the last price seen is 15s or only 2 are listed at 30s,
no time may be in the future, and every recommendation row carries quote/conf/age/basis/flags.
All ids and prices are SYNTHETIC."""
import json
import re

import pytest

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.market import analysis as AN
from goldintel.market.history import DAY_MS
from goldintel.market.quote import TrustModel
from goldintel.markets import canonical_market
from goldintel.services import Services

NOW = 1_795_000_000_000 + 12 * 3_600_000
H = 3_600_000
M = "forever.us.pvp.horde"
MAT, OUT = 9_500_001, 9_500_002
TRUST_KEYS = ("quote", "conf", "age", "basis", "flags")


def _snap(ing, ts, mat_price, mat_n=10, mat_q=20, out_price=3000, tag=""):
    obs = [{"item_id": MAT, "quantity": mat_q, "unit_buyout": mat_price + i, "auction_ref": f"{tag}m{i}"}
           for i in range(mat_n)]
    obs += [{"item_id": OUT, "quantity": 5, "unit_buyout": out_price + 5 * i, "auction_ref": f"{tag}o{i}"} for i in range(6)]
    ing.import_bytes("addon", json.dumps({"observed_at": ts, "complete": True, "observations": obs}).encode(),
                     parser="json", market_id=M, scope="all")


def build(variant, hist_price=500, out_hist=3000, out_now=3000):
    AN.invalidate()
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    ing = IngestService(repo, clock=lambda: NOW)
    for d in range(10, 0, -1):
        for h in (2, 14):
            _snap(ing, NOW - d * DAY_MS - h * H, hist_price, out_price=out_hist + (d % 3) * 2 + (h % 5), tag=f"d{d}h{h}")
    if variant == "fresh":
        _snap(ing, NOW - H // 2, 1500, out_price=out_now, tag="now")
    elif variant == "stale":
        _snap(ing, NOW - 14 * H, 1500, out_price=out_now, tag="now")
    elif variant == "thin_spike":
        _snap(ing, NOW - H // 2, 3000, mat_n=2, mat_q=1, out_price=out_now, tag="now")
    elif variant in ("baseline", "crash"):
        _snap(ing, NOW - H // 2, 500, out_price=out_now, tag="now")
    pid = repo.profession_id("Engineering")
    repo.upsert_recipe(recipe_id=1, name="Widget", profession_id=pid, reagents=[(MAT, 2)], outputs=[(OUT, 1, 1)],
                       source="test", verification="confirmed")
    repo.conn.execute("""INSERT INTO recipe_catalog (recipe_id,name,profession,skill_line,reagents,makes_item,makes_qty,
                         orange,yellow,green,grey,learn) VALUES (1,'Widget','Engineering',202,?,?,1,1,20,40,60,'auto')""",
                      (json.dumps([[MAT, 2]]), OUT))
    cid = repo.upsert_character("Crafter", "us", faction="horde")
    repo.set_known_recipes(cid, {1}, NOW)
    repo.set_profession(cid, pid, 1, 300, NOW)
    repo.commit()
    svc = Services(repo, clock=lambda: NOW)
    svc.refresh_rollups(NOW - 20 * DAY_MS)
    return svc, cid


@pytest.fixture(scope="module")
def worlds():
    return {v: build(v) for v in ("baseline", "fresh", "stale", "thin_spike")}


def widget(cr):
    return next(x for x in cr["all"] if x["recipe_id"] == 1)


def assert_trust_row(row):
    for k in TRUST_KEYS:
        assert k in row, (k, sorted(row))
    assert isinstance(row["flags"], list)
    assert row["age"] is None or row["age"] >= 0


# ── the buy and sell quotes themselves ─────────────────────────────────────
def test_quotes_buy_vs_sell(worlds):
    m = lambda v: TrustModel(worlds[v][0].repo, worlds[v][0].h, M, NOW)
    q = m("stale").buy_price(MAT)                        # 5s median, 15s last seen 14 h ago
    assert q.value == 1500 and q.basis == "last_seen" and {"stale", "diverging"} <= set(q.flags)
    assert q.observed_at == NOW - 14 * H and q.age_s == 14 * 3600
    s = m("stale").sell_price(MAT)                      # selling: the lower of the two
    assert s.value == 500 and "stale" in s.flags
    t = m("thin_spike").buy_price(MAT)                  # 2 listings at 30s: that IS the buy price
    assert t.value >= 3000 and t.basis == "live" and "lone_high" in t.flags and "only 2 listed" in t.label
    ts = m("thin_spike").sell_price(MAT)                # selling: guarded to the median
    assert ts.value == 500 and ts.basis == "median" and "lone_high" in ts.flags
    w = m("thin_spike").walk(MAT, 100)
    assert w["total"] is None and w["available"] == 2 and not w["depth_ok"]
    assert m("stale").walk(MAT, 10)["total"] is None   # a 14-hour-old ladder is never walked
    f = m("fresh").buy_price(MAT)
    assert f.value >= 1500 and f.basis == "live" and f.flags == ()


def test_no_time_is_ever_in_the_future(worlds):
    for v, (svc, cid) in worlds.items():
        m = TrustModel(svc.repo, svc.h, M, NOW)
        for item in (MAT, OUT):
            for q in (m.buy_price(item), m.sell_price(item), m.median_price(item)):
                assert q.observed_at is None or q.observed_at <= NOW, (v, item, q)
            a = m.analysis(item)
            assert a.median_observed_at is None or a.median_observed_at <= NOW
        for method in ("current", "historical"):
            for r in svc.crafting(M, method=method)["all"]:
                assert r["data_as_of"] is None or r["data_as_of"] <= NOW, (v, method, r["data_as_of"])


def test_stale_median_never_outscores_a_fresh_live_price(worlds):
    stale = TrustModel(worlds["stale"][0].repo, worlds["stale"][0].h, M, NOW)
    fresh = TrustModel(worlds["baseline"][0].repo, worlds["baseline"][0].h, M, NOW)
    live = fresh.buy_price(MAT).confidence
    assert stale.median_price(MAT).confidence < live
    assert stale.buy_price(MAT).confidence < live
    assert stale.analysis(MAT).confidence < fresh.analysis(MAT).confidence


# ── crafting (both methods) and the budget plan ────────────────────────────
def test_crafting_never_costs_the_stale_material_at_the_median(worlds):
    svc, _ = worlds["stale"]
    cr = svc.crafting(M, method="current", budget=200_000)
    r = widget(cr)
    assert r["reagents"][0]["unit_cost"] == 1500 and r["profit"] < 0          # 2 x 15s > what OUT nets
    assert r["data_as_of"] == NOW - 14 * H                                      # 14 h old, not "just now"
    assert r["basis"] == "last_seen" and {"stale", "diverging"} <= set(r["flags"])
    assert any(c["code"] == "material_not_current" for c in r["checks"])
    assert cr["budget_plan"]["crafts"] == [] and cr["budget_plan"]["shopping"] == []
    assert_trust_row(r)
    assert r["conf"] < widget(worlds["baseline"][0].crafting(M))["conf"]


def test_budget_plan_skips_unlisted_materials_unless_opted_in(worlds):
    svc, _ = worlds["stale"]
    bp = svc.crafting(M, method="historical", budget=200_000)["budget_plan"]
    assert bp["crafts"] == [] and any("isn't listed now" in x["why"] for x in bp["limited"])
    opt = svc.crafting(M, method="historical", budget=200_000, include_unlisted=True)["budget_plan"]
    assert opt["include_unlisted"] is True
    for s in opt["shopping"]:                       # opted in: flagged, never "listed"
        assert s["not_listed_now"] and "not_listed" in s["flags"]


def test_historical_method_warns_when_today_costs_more(worlds):
    for v in ("fresh", "stale", "thin_spike"):
        r = widget(worlds[v][0].crafting(M, method="historical"))
        chk = next(c for c in r["checks"] if c["code"] == "material_now_vs_basis")
        assert chk["level"] == "warn"
    # fresh: costed at the 5s median, listed at 15s now. profit_now = profit - 2 x (1500 - 500)
    r = widget(worlds["fresh"][0].crafting(M, method="historical"))
    chk = next(c for c in r["checks"] if c["code"] == "material_now_vs_basis")
    assert r["reagents"][0]["unit_cost"] == 500
    live_unit = TrustModel(worlds["fresh"][0].repo, worlds["fresh"][0].h, M, NOW).buy_price(MAT).value
    # the check is made on the profit before the expected deposit cost is taken off
    assert chk["profit_now"] == r["profit_before_deposit"] - 2 * (live_unit - 500)
    assert chk["profit_now"] < 0 < r["profit"]
    assert not any(c["code"] == "material_now_vs_basis"
                   for c in widget(worlds["baseline"][0].crafting(M, method="historical"))["checks"])


def test_baseline_is_still_recommended(worlds):
    """No regression: when the 5s price is live, the craft, the plan and the shuffle are still offered."""
    svc, cid = worlds["baseline"]
    cr = svc.crafting(M, budget=200_000)
    r = widget(cr)
    assert r["profit"] > 0 and r["basis"] == "live" and r["flags"] == [] and r["conf"] > 0.3
    assert cr["budget_plan"]["crafts"] and cr["budget_plan"]["crafts"][0]["name"] == "Widget"
    for s in cr["budget_plan"]["shopping"]:
        assert s["basis"] == "live" and not s["not_listed_now"]
    sh = svc.shuffles(M, character_id=cid)["shuffles"]
    assert sh and all(k in sh[0] for k in TRUST_KEYS)
    sl = svc.shopping_list(M, [(1, 50)])
    assert sl["complete"] and sl["expected_profit"] == sl["produce_net"] - sl["total_cost"]
    assert sl["buy"][0]["from_listings"] and sl["buy"][0]["basis"] == "live"


# ── shuffles, shopping list, planner ───────────────────────────────────────
@pytest.mark.parametrize("variant", ["stale", "thin_spike"])
def test_shuffles_never_buy_mat_at_5s(worlds, variant):
    svc, cid = worlds[variant]
    for f in svc.shuffles(M, character_id=cid)["shuffles"]:
        if f["start_item"] == MAT:
            assert f["buy"]["value"] >= 1500, f["buy"]
        for b in f["buys"]:
            if b["item"] == MAT:
                assert b["value"] >= 1500


def test_shopping_list_thin_spike_has_no_total_and_no_profit(worlds):
    sl = worlds["thin_spike"][0].shopping_list(M, [(1, 50)])
    line = next(x for x in sl["buy"] if x["item"] == MAT)
    assert line["total"] is None and line["available"] == 2 and not line["depth_ok"]
    assert line["ah_price"] >= 3000 and "short_depth" in line["flags"] and "lone_high" in line["flags"]
    assert "only 2 available" in line["note"]
    assert sl["complete"] is False and sl["expected_profit"] is None and MAT in sl["not_buyable_now"]
    assert_trust_row(line)


def test_shopping_list_stale_line_is_flagged_and_consistent(worlds):
    sl = worlds["stale"][0].shopping_list(M, [(1, 50)])
    line = next(x for x in sl["buy"] if x["item"] == MAT)
    assert line["ah_price"] == 1500 and line["total"] == 1500 * 100             # unit and total agree
    assert line["from_listings"] is False and line["estimate"] and "stale" in line["flags"]
    assert line["basis"] == "last_seen" and line["age"] == 14 * 3600
    assert sl["expected_profit"] is None


def test_planner_prices_and_walks_materials(worlds):
    stale = worlds["stale"]
    lv = stale[0].leveling(M, stale[1], "Engineering", 30, current=1)
    s = next(x for x in lv["shopping"] if x["item_id"] == MAT)
    assert s["unit"] == 1500 and {"stale", "diverging", "not_listed"} <= set(s["flags"])
    assert s["basis"] == "last_seen" and s["age"] == 14 * 3600
    thin = worlds["thin_spike"]
    s = next(x for x in thin[0].leveling(M, thin[1], "Engineering", 30, current=1)["shopping"] if x["item_id"] == MAT)
    assert s["listed_now"] == 2 and not s["depth_ok"] and "short_depth" in s["flags"]
    base = worlds["baseline"]
    s = next(x for x in base[0].leveling(M, base[1], "Engineering", 30, current=1)["shopping"] if x["item_id"] == MAT)
    # deep, live: the cost is the walk of the real listings (500..509c, 20 each), cheapest first
    n = s["buy"]
    want, left = 0, n
    for unit in range(500, 510):
        take = min(20, left)
        want += take * unit
        left -= take
    assert s["depth_ok"] and s["cost"] == want and s["basis"] == "live"


# ── cart, overview, advisor ────────────────────────────────────────────────
def test_cart_recheck_carries_the_quote(worlds):
    from goldintel import cartcheck
    svc, _ = worlds["stale"]
    items = [{"k": "x", "id": MAT, "q": 100, "max": 600, "from": "horde", "group": "item", "market": M,
              "price": 500, "seen": NOW - 3 * DAY_MS, "sell": 3000}]
    r = cartcheck.recheck(svc, items, market_hint=M, now=NOW)["x"]
    assert {"stale", "moved_up", "over_limit"} <= set(r["flags"])
    assert r["buy_now"] == 1500 and r["basis"] == "last_seen" and "diverging" in r["trust_flags"]
    new = [{"k": "y", "id": MAT, "q": 10, "max": 2000, "from": "horde", "group": "item", "market": M}]
    cartcheck.fill_prices(svc, new, {}, M, NOW)
    assert new[0]["price"] == 1500 and new[0]["basis"] == "last_seen"     # never priced at the 5s median


def test_overview_and_advisor_dont_recommend_the_stale_craft(worlds):
    from goldintel.advisor.advisor import Advisor
    for v in ("stale", "thin_spike", "fresh"):
        svc, cid = worlds[v]
        assert svc.overview(M)["best_craft"] is None, v
        ans = Advisor(svc).ask("what should I craft?", character_id=cid)
        text = ans.get("answer") or ans.get("text") or str(ans)
        assert "Widget" not in text and not re.search(r"data -\d", text), text
    svc, cid = worlds["baseline"]
    bc = svc.overview(M)["best_craft"]
    assert bc["name"] == "Widget" and all(k in bc for k in TRUST_KEYS)
    text = Advisor(svc).ask("what should I craft?", character_id=cid).get("answer") or ""
    assert "Widget" in text and "data 30 min old" in text and re.search(r"confidence \d\.\d\d \((high|medium|low)\)", text)


# ── falling markets ────────────────────────────────────────────────────────
def test_falling_market_material_and_output():
    # history 15s, the market now 5s: no flip buys, the sell side is the live 5s (flag falling)
    svc, _ = build("crash", hist_price=1500)
    for st in ("balanced", "aggressive", "rare", "long_term"):
        assert not [o for o in svc.flips(M, st, short_history=False)["opportunities"] if o["item_key"] == str(MAT)]
    q = TrustModel(svc.repo, svc.h, M, NOW).sell_price(MAT)
    assert q.value < 600 and q.basis == "live" and "falling" in q.flags
    # the crafted OUTPUT falls: 30s history, 10s now. Crafting sells at the live 10s, not the median
    svc, _ = build("baseline", out_hist=3000, out_now=1000)
    r = widget(svc.crafting(M))
    assert r["outputs"][0]["unit_value"] <= 1100 and "falling" in r["outputs"][0]["flags"]
    assert r["profit"] < 1000
    # ... and when it isn't current, the lower of the median and the last price seen
    svc, _ = build("stale", out_hist=3000, out_now=1000)
    q = TrustModel(svc.repo, svc.h, M, NOW).sell_price(OUT)
    assert q.value <= 1100 and {"stale", "diverging", "falling"} <= set(q.flags)
