"""Business-logic corrections (audit Prompt 14): mathematical verification of every changed formula, with
the engine reproductions (scratch/engine t01/t02/t03/t05) as regression tests. SYNTHETIC values."""
import json
import math

import pytest

from goldintel.db.repository import SQLiteRepository
from goldintel.market.expiry import (DepositRisk, apply, days_to_sell, expected_sold_fraction, expected_value,
                                     max_units_within, sold_share_relists)

M = "forever.us.pvp.horde"
NOW = 1_795_000_000_000
H = 3_600_000
DAY = 86_400_000


# ── GI-013: expected value ─────────────────────────────────────────────────
def test_sold_share_over_relists_closed_form():
    assert sold_share_relists(0.1, 3) == pytest.approx(1 - 0.9 ** 3) == pytest.approx(0.271)   # 72.9% never sell
    assert sold_share_relists(0.0, 3) == 0.0 and sold_share_relists(1.0, 3) == 1.0
    assert sold_share_relists(0.5, 0) == 0.0 and sold_share_relists(0.5, -2) == 0.0           # no listing: nothing
    assert sold_share_relists(-0.3, 3) == 0.0 and sold_share_relists(1.7, 3) == 1.0           # p clamped to [0,1]
    assert sold_share_relists(1e-9, 3) == pytest.approx(3e-9, rel=1e-6)                       # tiny p
    assert sold_share_relists(0.01, 10_000) == pytest.approx(1.0)                             # many relists


def test_expected_value_with_vendor_salvage():
    ev = expected_value(10_000, 10, 0.271, salvage_unit=100)
    # 27.1% of 10,000 sells; the other 7.29 units go to a vendor at 100c
    assert ev["expected_revenue"] == round(10_000 * 0.271 + 7.29 * 100) == 3439
    assert ev["lost"] == 10_000 - 3439 and ev["unsold_units"] == 7.29 and ev["salvage"] == 729
    assert expected_value(10_000, 10, 1.0, 100)["lost"] == 0                                  # all sell: no change
    assert expected_value(10_000, 10, 0.0, 0)["expected_revenue"] == 0                        # nothing sells, no vendor
    assert expected_value(0, 0, 0.5, 10)["lost"] == 0                                         # zero units
    assert expected_value(10_000, 10, 1.5, -5)["lost"] == 0                                   # clamps, no negative salvage
    big = expected_value(10**15, 10**6, 0.5, 10**3)                                           # huge values
    assert big["expected_revenue"] == round(10**15 * 0.5 + 0.5 * 10**6 * 10**3)


def test_apply_turns_the_profit_into_an_expectation_p_0_1():
    # acceptance (P3-05): p = 0.1 a listing, 3 relists -> a reduced expected revenue
    row = {"profit": 4000, "cost": 6000, "roi": 0.667, "explanation": [], "assumptions": ["sell-through ... assumed 100% (optimistic)"]}
    sell = {"fraction": round(sold_share_relists(0.1, 3), 4), "source": "your auctions", "basis": "p 10%", "horizon_days": 1}
    apply(row, {"known": False, "basis": "deposit not known"}, profit_key="profit", cost_key="cost",
          sell=sell, net_revenue=10_000, units=10, salvage_unit=50)
    lost = 10_000 - round(10_000 * 0.271 + 10 * 0.729 * 50)
    assert row["profit_if_all_sell"] == 4000 and row["profit"] == 4000 - lost < 0
    assert row["sell_through"]["sold_share"] == 0.271 and row["roi"] == round(row["profit"] / 6000, 4)
    assert not any("assumed 100%" in a for a in row["assumptions"])
    # unknown sell-through: profit unchanged, row marked theoretical
    r2 = {"profit": 4000, "assumptions": []}
    apply(r2, {"known": False, "basis": "x"}, profit_key="profit", sell={"fraction": None, "basis": "demand unknown"},
          net_revenue=10_000, units=10)
    assert r2["profit"] == 4000 and r2["theoretical"] and r2["assumptions"][0].startswith("theoretical")


def test_sell_through_measured_and_formula():
    repo = SQLiteRepository()
    risk = DepositRisk(repo, NOW)
    assert risk.sell_through(M, 1, 0, None)["fraction"] is None                 # nothing to sell
    assert risk.sell_through(None, 1, 5, None)["fraction"] is None
    unk = risk.sell_through(M, 1, 5, None)
    assert unk["fraction"] is None and "theoretical" in unk["basis"]
    # formula: V (middle) 3/day, share 25%, H = 3 listings x 8 h = 1 day, nothing cheaper
    d = {"units_per_day": 3.0, "sizing_per_day": 2.0}
    st = risk.sell_through(M, 1, 2, d)
    lam = 0.25 * 3.0 * 1.0
    assert st["horizon_days"] == 1.0 and st["fraction"] == pytest.approx(round(expected_sold_fraction(lam, 2), 4))
    # sized on 7 days: the horizon follows; cheaper stock first
    st7 = risk.sell_through(M, 1, 2, d, cheaper=6, horizon_days=7)
    assert st7["fraction"] == pytest.approx(round(expected_sold_fraction(0.25 * (3.0 * 7 - 6), 2), 4))
    # cheaper stock larger than all demand: nothing sells
    assert risk.sell_through(M, 1, 2, d, cheaper=10**6)["fraction"] == 0.0
    # zero demand measured: 0, not "unknown"
    assert risk.sell_through(M, 1, 2, {"units_per_day": 0.0, "sizing_per_day": 0.0})["fraction"] == 0.0


def test_days_to_sell_includes_cheaper_stock():
    # GI-046: the market clears the cheaper units first, then you win your share
    assert days_to_sell(10, 0, 10, 0.25) == pytest.approx(4.0)
    assert days_to_sell(10, 30, 10, 0.25) == pytest.approx(3.0 + 4.0)
    assert days_to_sell(0, 0, 10, 0.25) == 0.0
    for bad in (None, 0, -1):
        assert days_to_sell(10, 5, bad, 0.25) is None                        # unknown / zero demand
    assert days_to_sell(10, 5, 10, 0) is None                                # no share: never
    assert days_to_sell(10, -5, 10, 0.25) == pytest.approx(4.0)              # negative cheaper ignored


def test_max_units_within_the_horizon():
    # (ahead + pool - n)/V + n/(V s) <= H  ->  n <= (V H - ahead - pool) s / (1 - s)
    n = max_units_within(14, 10, 0.25, 0, 60)
    assert n == 26 and days_to_sell(26, 34, 10, 0.25) <= 14 < days_to_sell(27, 33, 10, 0.25)
    assert max_units_within(14, 10, 0.25, 100, 60) == 0                      # cheaper stock alone fills the horizon
    assert max_units_within(14, 10, 1.0, 0, 60) == 60                        # all buyers yours
    assert max_units_within(1000, 10, 0.25, 0, 60) == 60                     # never more than the pool
    for v in (None, 0, -3):
        assert max_units_within(14, v, 0.25, 0, 60) == 0
    assert max_units_within(0, 10, 0.25, 0, 60) == 0 and max_units_within(14, 10, 0.25, 0, 0) == 0


def test_t03_every_strategy_needs_demand_evidence():
    """Engine t03: aggressive / rare / long_term bought 60 units on no demand (profit 21000, days None)."""
    from test_engines import FM, MKT, ORE, H as EH, _flip_market, Market
    from goldintel.flipping.engine import STRATEGIES, evaluate_flip
    from goldintel.market.analysis import analyse_item
    mk = Market()
    now = _flip_market(mk)
    a = analyse_item(mk.repo, mk.h, MKT, str(ORE), now + EH)
    for name in ("aggressive", "rare", "long_term"):
        opp, why = evaluate_flip(mk.repo, a, STRATEGIES[name], house_type="faction", fee_model=FM, short_history=True)
        assert opp is None and "no demand evidence" in why[0], name
    a.demand = {"units_per_day": 0.0, "sizing_per_day": 0.0, "method": "t"}
    assert "no sales seen" in evaluate_flip(mk.repo, a, STRATEGIES["rare"], house_type="faction", fee_model=FM)[1][0]
    # long_term (no days limit) is still capped: 30 days of demand
    a.demand = {"units_per_day": 5.0, "sizing_per_day": 5.0, "method": "t"}
    opp, why = evaluate_flip(mk.repo, a, STRATEGIES["long_term"], house_type="faction", fee_model=FM, short_history=True)
    assert opp is not None, why
    # (60 - n)/5 + n/1.25 <= 30  ->  n <= (150 - 60) x 0.25 / 0.75 = 30
    assert opp.horizon_days == 30 and opp.units_available == 30 and opp.est_days_to_sell <= 30


# ── GI-047: impact on the average ──────────────────────────────────────────
def test_impact_calibrated_on_the_average_of_a_linear_book():
    from goldintel.market.analysis import Listing
    from goldintel.market.impact import average_premium, discount
    v = 100                                     # units a day; price rises 10% per day of sales, linearly
    book = [Listing(round(10_000 * (1 + 0.10 * q / v)), 1, 1) for q in range(0, 1000)]
    for mult in (0.5, 1, 2, 4):
        q = v * mult
        marginal = 0.10 * mult
        avg = average_premium(book, q)
        # the true (discrete) average 0.10 x (q-1)/2/V, about half the marginal 0.10 x q/V
        assert avg == pytest.approx(0.10 * (q - 1) / 2 / v, rel=1e-3) and avg == pytest.approx(marginal / 2, rel=0.03)
        k = avg / math.sqrt(mult)
        assert discount(k, q, v, 1) == pytest.approx(avg, rel=1e-9) if mult == 1 else True
    # t01: the old calibration gave 0.20 at Q = 2V against a true 0.10
    assert average_premium(book, 200) == pytest.approx(0.10, rel=0.01)
    assert average_premium(book, 0.5) is None and average_premium([], 5) is None
    assert average_premium(book[:3], 10) is None                             # book thinner than q
    assert average_premium([Listing(0, 5, 1), Listing(10, 5, 1)], 3) is None  # no positive floor


# ── GI-049: disenchant credit needs Enchanting ─────────────────────────────
def test_pick_never_credits_de_without_the_skill():
    from goldintel.crafting.madecredit import pick
    assert pick("best", 10, 500, 1401) == ("de", 1401)                       # t02: the old answer
    assert pick("best", 10, 500, 1401, de_ok=False) == ("ah", 500)
    assert pick("de", 10, 500, 1401, de_ok=False) == ("ah", 500)
    assert pick("de", 10, None, 1401, de_ok=False) == ("vendor", 10)
    assert pick("de", None, None, 1401, de_ok=False) == (None, 0)
    assert pick("vendor", 10, 500, 1401, de_ok=False) == ("vendor", 10)


# ── ENG-012: theoretical GPH stack sizes ───────────────────────────────────
def test_theoretical_gph_counts_stack_size_and_vendor():
    from goldintel.crafting.valuation import UserCostProvider
    from goldintel.farming.engine import theoretical_gph
    from goldintel.fees import FeeModel
    repo = SQLiteRepository()
    repo.conn.execute("INSERT INTO loot_table_entry (npc_id, item_id, drop_rate, sample_size, source, verification, avg_quantity) "
                      "VALUES (5, 101, 0.3, 200, 'everloot', 'confirmed', 4), (5, 102, 0.5, 200, 'everloot', 'confirmed', NULL),"
                      " (5, 103, 1.0, 200, 'everloot', 'confirmed', 2)")
    repo.conn.execute("INSERT INTO item (item_id, vendor_sell, source, updated_at) VALUES (103, 50, 'test', 0)")
    t = theoretical_gph(repo, npc_ids=[5], kills_per_hour=100, prices=UserCostProvider({101: 100, 102: 10, 103: 10}),
                        fee_model=FeeModel(), house_type="faction")
    lines = {l["item_id"]: l for l in t["lines"]}
    assert lines[101]["value_per_hour"] == 0.3 * 100 * 4 * 100 == 12_000         # t02: 3000 before (no stack)
    assert lines[102]["per_hour"] == 50 and lines[102]["avg_quantity"] == 1       # unknown stack: 1, flagged
    assert lines[103]["sold_to"] == "vendor" and lines[103]["value_per_hour"] == 200 * 50
    assert t["vendor_gph"] == 10_000 and t["gross_gph"] == 12_000 + 500 + 10_000
    assert t["net_gph"] == t["gross_gph"] - math.ceil(12_000 * 0.05) - math.ceil(500 * 0.05)
    assert any("1 where unknown" in a for a in t["assumptions"])


# ── GI-093: minor engine maths ─────────────────────────────────────────────
def test_gamma_quantile_exact_at_small_shape():
    from goldintel.market.demand import _gamma_q, gamma_quantile
    # exact values (scipy.stats.gamma.ppf): Gamma(1) is Exp(1): q(p) = -ln(1-p)
    for p in (0.1, 0.5, 0.9):
        assert gamma_quantile(1.0, p) == pytest.approx(-math.log(1 - p), rel=1e-9)
    assert gamma_quantile(0.1, 0.9) == pytest.approx(0.2662, abs=5e-4)         # WH gave 0.19
    assert _gamma_q(1.0, -1.2816) == pytest.approx(0.1054, abs=5e-4)           # WH gave 0.098
    assert _gamma_q(30.1, -1.2816) / 1.1 == pytest.approx(21.2, abs=0.05)      # large shape: unchanged
    assert gamma_quantile(2.0, 0.0) == 0.0 and gamma_quantile(2.0, 1.0) == float("inf")
    assert gamma_quantile(1e-3, 0.5) >= 0.0


def test_from_rows_ignores_rows_without_pairs():
    from goldintel.market.demand import from_rows
    row = {"day": 100, "sales_est": 5.0, "sales_lo": 5, "sales_hi": 5, "partial": 5, "early": 0, "cancels": 0,
           "ambiguous": 0, "events": 5, "span_ms": 0, "pairs": 0, "rough_pairs": 0, "max_gap_ms": 0, "sold_value": 500,
           "source": "blizzard_api"}
    assert from_rows([row], 100) is None                                        # ENG-014: used to raise TypeError
    good = {**row, "span_ms": DAY, "pairs": 24, "max_gap_ms": H}
    d = from_rows([row, good], 100)
    assert d is not None and d["coverage"]["pairs"] == 24


def test_lifecycle_never_seen_sales_carry_their_value():
    from goldintel.market import lifecycle
    import inspect
    src = inspect.getsource(lifecycle.classify_pair) if hasattr(lifecycle, "classify_pair") else inspect.getsource(lifecycle)
    assert "sold_value += invisible_value" in src
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    assert (root / "data-repo" / "lifecycle.py").read_bytes() == (root / "core" / "goldintel" / "market" / "lifecycle.py").read_bytes()


def test_levelguide_learn_costs_counted_once_optimal_route():
    """ENG-010 (t02): a known 10c recipe vs a 0c one behind a 500c trainer fee, 1 -> 31: 300c, not 500c."""
    from goldintel.crafting.levelguide import Candidate, choose_learnables, route
    from goldintel.crafting.leveling import SkillBands
    bands = SkillBands(1, 100, 150, 200)
    known = Candidate(1, "Known", bands, cost=10, learn="known")
    fee = Candidate(2, "Fee", bands, cost=0, learn="trainer", learn_cost=500)
    r = route([known, fee], 1, 31)
    assert r["total_cost"] == 300 and r["learn_cost"] == 0                     # the old greedy: 500
    assert choose_learnables([known, fee], 1, 31, {1}) == {1}
    # over 100 points the fee pays for itself: learnt
    assert 2 in choose_learnables([known, fee], 1, 101, {1})
    # the only recipe past a skill is always learnt
    late = Candidate(3, "Late", SkillBands(40, 60, 70, 80), cost=5, learn="trainer", learn_cost=10_000)
    early = Candidate(4, "Early", SkillBands(1, 20, 30, 40), cost=5, learn="known")
    assert 3 in choose_learnables([early, late], 1, 60, {4})


# ── GI-048: scorecard ──────────────────────────────────────────────────────
def test_block_bootstrap_is_wider_for_same_day_signals_and_deterministic():
    from goldintel.flipping.scorecard import block_bootstrap_ci, stats
    import random
    rng = random.Random(3)
    day_effect = {d: rng.gauss(0, 0.2) for d in range(10)}
    rets = [day_effect[d] + rng.gauss(0, 0.02) for d in range(10) for _ in range(10)]
    days = [d for d in range(10) for _ in range(10)]
    iid = stats(rets, [None] * 100)["net_ci90"]
    blk = stats(rets, [None] * 100, days=days)["net_ci90"]
    assert (blk[1] - blk[0]) > 2 * (iid[1] - iid[0])                          # correlated days: much wider
    assert block_bootstrap_ci(rets, days) == block_bootstrap_ci(rets, days)  # fixed seed
    assert block_bootstrap_ci(rets[:4], days[:4]) is None                     # under 5 values
    assert block_bootstrap_ci([0.1] * 10, [5] * 10) is None                   # one day: nothing to resample
    assert stats([0.1] * 10, [None] * 10, days=[1] * 10)["ci_method"] == "by-day block bootstrap"


def test_legacy_scorecard_judges_at_the_horizon_not_hindsight():
    from goldintel.services import Services
    from goldintel.markets import canonical_market
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    d0 = (NOW - 20 * DAY) // DAY

    def daily(day, v):
        repo.save_price_daily({"market_id": M, "item_key": "765", "day": day, "min_unit": v, "p10_unit": v,
                               "median_unit": v, "mean_unit": v, "max_unit": v, "market_value": v, "units_listed": 50,
                               "listings": 5, "snapshots": 24, "outliers_removed": 0, "sources": "blizzard_api",
                               "confidence": 1, "computed_at": 1})
    daily(d0, 100)
    daily(d0 + 3, 200)                    # spiked on day 3 (hindsight win) ...
    daily(d0 + 7, 90)                     # ... but down at the horizon: a loss
    repo.conn.execute("INSERT INTO deal_alert (alert_key, kind, market_id, item_key, title, value, created_at) "
                      "VALUES ('b','buy_signal',?,'765','BUY',100,?)", (M, d0 * DAY + H))
    r = Services(repo, clock=lambda: NOW).scorecard(M, 7)
    s = r["signals"][0]
    assert s["status"] == "loss" and s["return_at_horizon"] == round(90 * 0.95 / 100 - 1, 4)
    assert s["best_return_hindsight"] == round(200 * 0.95 / 100 - 1, 4)
    assert r["hit_rate"] == 0.0 and r["hindsight_rate"] == 1.0 and "Hindsight" in r["note"]


# ── GI-045 / GI-044: vendor flips ──────────────────────────────────────────
def _vendor_market(age_ms: int, prices: dict):
    from goldintel.ingest.service import IngestService
    from goldintel.markets import canonical_market
    from goldintel.services import Services
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    for iid, (vend, _) in prices.items():
        repo.conn.execute("INSERT INTO item (item_id, name, vendor_sell, source, updated_at) VALUES (?,?,?,?,0)",
                          (iid, f"item {iid}", vend, "test"))
    obs = [{"item_id": iid, "quantity": 2, "unit_buyout": unit, "auction_ref": f"a{iid}"} for iid, (_, unit) in prices.items()]
    IngestService(repo, clock=lambda: NOW).import_bytes(
        "addon", json.dumps({"observed_at": NOW - age_ms, "complete": True, "observations": obs}).encode(),
        parser="json", market_id=M, scope="all")
    return Services(repo, clock=lambda: NOW)


def test_t05_ah_to_vendor_needs_a_recent_scan():
    prices = {501: (1000, 658)}                   # vendor pays 10s, listed at 6s 58c: +3s 42c a unit
    fresh = _vendor_market(2 * H, prices).vendor_flips_both(M)
    assert [r["item_id"] for r in fresh["ah_to_vendor"]] == [501] and not fresh["scan_stale"]
    assert fresh["ah_to_vendor"][0]["profit"] == 2 * 342 and fresh["scan_age_h"] == 2.0
    stale = _vendor_market(10 * DAY, prices).vendor_flips_both(M)
    assert stale["ah_to_vendor"] == [] and stale["scan_stale"] and "scan again" in stale["ah_to_vendor_note"]
    assert stale["scan_age_h"] == 240.0


def test_ah_to_vendor_minimum_return():
    # 87.00s -> 87.08s (0.09%, 8c) is dropped; +50c or +5% pass
    prices = {601: (8708, 8700), 602: (1050, 1000), 603: (1100, 1050), 604: (151, 100)}
    rows = {r["item_id"] for r in _vendor_market(H, prices).vendor_flips_both(M)["ah_to_vendor"]}
    assert rows == {602, 603, 604}
    # 602: +50c (exactly the copper minimum); 603: +50c; 604: +51c and 51%


def test_vendor_items_at_0c_or_with_extended_cost_are_not_gold_prices():
    from goldintel.sources.community import save_world_records
    repo = SQLiteRepository()
    counts = {"vendor": 0}
    save_world_records(repo, [{"kind": "vendor", "vendorNpcId": 1, "capturedAt": "2026-11-04T12:00:00.000Z", "items": [
        {"itemId": 10, "priceCopper": 0}, {"itemId": 11, "priceCopper": 500, "extendedCost": 7},
        {"itemId": 12, "priceCopper": 400}, {"itemId": 13, "priceCopper": -4}, {"itemId": 14}]}], counts)
    assert {r["item_id"] for r in repo.query("SELECT item_id FROM vendor_price")} == {12}
    assert counts["vendor_items_skipped"] == 4
    # rows already stored at 0c (older databases) are ignored by the vendor flip finder
    repo.add_vendor_price(2, "npc 2", 20, 0, 1, False, 1, "everloot")
    assert 20 not in repo.vendor_buy_prices() and 12 in repo.vendor_buy_prices()


# ── GI-094: ledger ─────────────────────────────────────────────────────────
def test_ledger_files_ah_sales_and_deposits():
    from goldintel.ledger import ledger
    assert ledger.addon_category("auction_post", -300) == ("auction_deposit", 0.85)
    assert ledger.addon_category("auction", -300)[0] == "auction_spend"
    repo = SQLiteRepository()
    cid = repo.upsert_character("Me", "us", faction="horde")
    repo.conn.execute("INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, quantity, gross, cut, "
                      "deposit, net, fingerprint) VALUES (?, 'sale', ?, ?, 1, 1, 1000, 50, 20, 970, 'f1')", (cid, NOW - H, M))
    for i, (amt, at) in enumerate(((970, NOW), (970, NOW + 60_000), (500, NOW))):
        ledger.record(repo, ledger.TxIn(cid, at, amt, "mail_in", "addon", f"r{i}", 0.6))
    assert ledger.mark_auction_sales(repo) == 1                                # one sale mail explains one take
    cats = [r["category"] for r in repo.query("SELECT category FROM gold_transaction ORDER BY tx_id")]
    assert cats == ["auction_sale", "mail_in", "mail_in"]
    assert ledger.mark_auction_sales(repo) == 0                                # idempotent
    s = ledger.summary(repo, since=0, until=NOW + DAY)
    assert s is not None
