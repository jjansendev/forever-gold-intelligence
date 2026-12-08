"""Regression tests for the gold-engine findings of the full-system bug hunt, part 2 (valuation, income, market
statistics, calibration, signals, services numbers). Formulas are stated with hand-computed values; each test is
ported from the GB's reproduction under docs/audits/full-system-bug-hunt/reproductions/. All data SYNTHETIC."""
import json
import math
import struct
import sys
from pathlib import Path

import pytest

from goldintel.db.repository import SQLiteRepository
from goldintel.market.history import DAY_MS, PriceView, epoch_day
from goldintel.market.lifecycle import FIELDS
from goldintel.markets import canonical_market as cm

ROOT = Path(__file__).resolve().parents[2]
H = 3_600_000
MKT = "forever.us.pvp.horde"


class A:
    """A stand-in ItemAnalysis for the trust model (reproductions/engine/t08_misc.py F)."""
    live = False; observed_at = 1_000_000; source = "addon"; market_value = None; raw_live_value = None
    last_value = 400; hist_median_30d = 1000; days_of_history = 20; flags = []; demand = {"label": "rough"}
    volatility_30d = 0.1; listings = 3; units = 30; snapshots_24h = 1; median_observed_at = 1_000_000
    lone_high = False


# ── GB-027 (ENG-004): net worth on the sell quote, not a lone high listing ─────────────────────
def test_gb027_worth_values_a_lone_high_listing_at_the_median():
    """t09: one live listing at 500,000c over a 30-day median of 5,000c (20 days); 20 held. The sell quote:
    raw 500,000 >= 5 x 5,000 -> the median. Stock = 20 x 5,000 = 100,000c (the old value: 10,000,000c)."""
    from goldintel import worth
    from goldintel.market.quote import TrustModel
    now = 10 ** 12
    a = A()
    a.live, a.observed_at, a.raw_live_value, a.market_value = True, now - 60_000, 500_000, 5_000
    a.hist_median_30d, a.lone_high = 5_000, True
    tm = TrustModel(None, None, "m", now)
    tm._a["123"] = a
    v = worth.item_value(None, "m", 123, 25, now, {"m": tm})
    assert (v["unit"] * 20, v["basis"]) == (100_000, "ah_median")


def test_gb027_worth_not_live_takes_the_lower_of_median_and_last_seen():
    from goldintel import worth
    from goldintel.market.quote import TrustModel
    now = 1_000_000 + 3 * DAY_MS
    tm = TrustModel(None, None, "m", now)
    tm._a["5"] = A()                       # not live; median 1,000c (20 days); last seen 400c
    v = worth.item_value(None, "m", 5, None, now, {"m": tm})
    assert (v["unit"], v["basis"]) == (400, "ah_last_seen")     # min(1000, 400)


# ── GB-028 (ENG-005): routes value an unscanned material at the sell quote ──────────────────────
def test_gb028_route_value_uses_the_sell_quote_when_not_live():
    """t08 F: not live, last seen 400c, median 1,000c -> the sell quote 400c (the plain median said 1,000c).
    Unit after the 5% faction cut: int(400 x 0.95) = 380c."""
    from goldintel.farming.route_value import ItemValuer
    from goldintel.fees import FeeModel

    class Repo:
        def items(self, ids):
            return {}

    class Hist:
        repo = Repo()
    now = 1_000_000 + 3 * DAY_MS
    v = ItemValuer(Repo(), Hist(), "m", now, FeeModel(), "faction")
    v.cur.model._a["5"] = A()
    out = v.value(5)
    assert out["unit"] == 380 and out["ah_gross"] == 400 and out["basis"] == "AH last seen after 5% cut"


# ── GB-029 (ENG-003): realised farming income without the refunded deposit ─────────────────────
def test_gb029_realised_farming_income_excludes_the_refunded_deposit():
    """t08 A: 20 units, gross 10,000c, cut 500c, deposit 600c refunded, mail money 10,100c, 1 h session.
    Income = gross - cut = 9,500c (the mail's 10,100c includes the 600c deposit you paid at posting)."""
    from goldintel.farming import realized as R

    class FakeRepo:
        def query(self, sql, args=()):
            if "FROM farming_session WHERE" in sql:
                return [{"session_id": 1, "started_at": 0, "ended_at": H, "consumables_cost": 0, "notes": "{}"}]
            if "FROM farming_session_item" in sql:
                return [{"session_id": 1, "item_id": 7, "quantity": 20}]
            if "kind='purchase'" in sql:
                return []
            if "kind='sale'" in sql:
                return [{"item_id": 7, "occurred_at": 10_000_000, "quantity": 20, "gross": 10000, "cut": 500,
                         "net": 10100, "deposit": 600}]
            return []
    out = R.realized_by_session(FakeRepo())[1]
    assert out["ah_sales"] == 9_500 and out["realized_gph"] == 9_500
    # only the mail's money known: net - deposit = 10,100 - 600
    assert R._sale_net({"gross": None, "cut": None, "net": 10100, "deposit": 600}) == 9_500


# ── GB-057/058: cost floor = cost after the cut + expected deposit loss; unrounded cost basis ────
def test_gb057_cost_floor_formula():
    from goldintel import posting
    # t08 C: cost 1,000c, cut 5%: break-even on a sale = ceil(1000/0.95) = ceil(1052.63) = 1053 (was 1116 with
    # the refunded 60c grossed up). Expected deposit loss 60 x P(expire) 0.5 = 30: ceil(1052.63 + 30) = 1083.
    assert posting.cost_floor(1000, 0.05) == 1053
    assert posting.cost_floor(1000, 0.05, 60 * 0.5) == 1083


def test_gb057_expected_deposit_loss_from_mail(tmp_path):
    """deposit_losses: deposit per unit (sale mail, median) x P(expire) = (expired + 1) / (sold + expired + 2).
    Item 1: deposit 40c on a 4-unit sale = 10c/unit; 1 sale + 1 expiry -> P = 2/4 = 0.5 -> 5c/unit."""
    from goldintel.flipping.scorecard import deposit_losses
    repo = SQLiteRepository(str(tmp_path / "d.db"))
    cid = repo.upsert_character("A", "us", faction="horde")
    for kind, at, dep in (("sale", 1, 40), ("expired", 2, None)):
        repo.conn.execute("INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, quantity, "
                          "gross, deposit, fingerprint) VALUES (?,?,?,?,1,4,400,?,?)", (cid, kind, at, MKT, dep, f"f{at}"))
    repo.commit()
    d = deposit_losses(repo)["1"]
    assert (d["deposit"], d["p_expire"], d["loss"]) == (10, 0.5, 5)


def test_gb058_cost_basis_is_sent_unrounded():
    from goldintel.posting import _num
    assert _num(1000.4) == "1000.4" and _num(1000) == "1000" and _num(3.33333333) == "3.3333" and _num(0) == "0"


# ── GB-038 (APP-005): portfolio Unrealized only over positions with a live price ────────────────
def test_gb038_unrealized_excludes_positions_without_a_live_price(tmp_path):
    """Two open positions: 10 x 100c with a live price 150c (value 1,500), 10 x 1,000c not live.
    Unrealized = 1,500 - 1,000 = +500 (the old KPI was 1,500 - 11,000 = -9,500)."""
    from goldintel.services import Services
    repo = SQLiteRepository(str(tmp_path / "p.db"))
    repo.upsert_market(cm("us", "pvp", "horde"))
    for key, cost in (("11", 100), ("12", 1000)):
        repo.conn.execute("INSERT INTO portfolio_position (market_id, item_key, quantity, unit_cost, acquired_at, status, "
                          "source) VALUES (?,?,?,?,?,?,?)", (MKT, key, 10, cost, 1, "open", "manual"))
    repo.commit()
    svc = Services(repo, clock=lambda: 10 ** 12)
    svc.h.live_price = lambda m, k, now, **kw: (PriceView(m, k, 150, False, now - 60_000, "addon", 150, None, None)
                                          if k == "11" else PriceView(m, k, None, True, None, None, None, None, None))
    d = svc.portfolio()
    assert d["open_cost"] == 11_000 and d["open_value_live"] == 1_500
    assert d["open_cost_live"] == 1_000 and d["unrealized_live"] == 500 and d["open_unpriced"] == 1


# ── GB-059 (ENG-017): two listings get the 10x outlier rule ─────────────────────────────────────
def test_gb059_two_listings_screen_a_lone_low_outlier():
    """t01: 1c x1 + 100,000c x20. The unit-weighted median is 100,000 (20 of 21 units); 1c is > 10x below:
    a low outlier. mv = mean of the cheapest ceil(0.15 x 20) = 3 kept units = 100,000 (was 75,000)."""
    from goldintel.market.stats import Listing, snapshot_stats
    st = snapshot_stats([Listing(1, 1), Listing(100_000, 20)])
    assert st.market_value == 100_000 and st.outliers_low == 1
    assert st.min_unit == 1 and st.min_kept_unit == 100_000
    # two listings within 10x of each other: both kept
    st = snapshot_stats([Listing(50_000, 1), Listing(100_000, 20)])
    assert st.outliers_low == 0 and st.min_kept_unit == 50_000


def test_gb059_data_repo_parity_on_two_listings():
    sys.path.insert(0, str(ROOT / "data-repo"))
    import fetch
    from goldintel.market.stats import Listing, snapshot_stats
    for rows in ([(1, 1), (100_000, 20)], [(10, 5), (20, 5)], [(7, 3), (700, 3)]):
        ours = snapshot_stats([Listing(u, q) for u, q in rows])
        theirs = fetch.snapshot_stats(rows)
        assert theirs[2] == ours.median_unit and theirs[5] == ours.market_value
        assert theirs[8] == ours.outliers_low + ours.outliers_high


# ── GB-060 (ENG-018): the cross-AH sell price is the screened minimum ───────────────────────────
def test_gb060_cross_ah_sell_price_ignores_an_excluded_low_listing():
    """Destination: a junk 1c listing (excluded as an outlier) under 1,000c listings, median 1,000c. Sell price =
    min(1,000 screened min, 1,000 median) = 1,000; buy_below = floor(1000 x 0.95 / 1.15) = 826 -> the 100c listings
    are bought (the raw 1c minimum killed the flip: 'not cheap enough')."""
    from goldintel.fees import FeeModel
    from goldintel.flipping.crossah import evaluate_cross
    from goldintel.market.analysis import ItemAnalysis

    class Repo:
        def observations(self, m, k, a, b):
            return [{"unit_buyout": 100, "quantity": 5, "listing_count": 1, "source": "addon", "observed_at": a,
                     "confidence": 1, "batch_id": 1}]

    def mk(**kw):
        base = dict(market_id="b", item_key="1", name="x", live=True, observed_at=1, source="addon", market_value=1000,
                    current_min=1, current_median=1000, listings=10, units=50, hist_avg_30d=1000, hist_median_30d=1000,
                    days_of_history=10, trends={}, volatility_30d=0.05, deviation_from_avg=None, supply_units_typical=50,
                    demand={"units_per_day": 40, "sizing_per_day": 30, "lo80": 30, "hi80": 60, "label": "rough",
                            "method": "lifecycle_v2"}, confidence=0.6)
        base.update(kw)
        a = ItemAnalysis(**{k: base[k] for k in ItemAnalysis.__dataclass_fields__ if k in base})
        a.current_min_kept = kw.get("current_min_kept")
        return a
    buy = mk(market_id="a", current_min=100, market_value=100, hist_median_30d=100)
    sell = mk(current_min_kept=1000)
    o, why = evaluate_cross(Repo(), buy, sell, buy_faction="horde", sell_faction="neutral", sell_house_type="neutral",
                            fee_model=FeeModel(), now=1)
    assert o is not None, why
    assert o.sell_unit == 1000 and "excluded as an outlier" in o.sell_basis


# ── GB-064 (ENG-010): sales_hi is an upper bound of sales_est ───────────────────────────────────
def test_gb064_lifecycle_sales_hi_includes_the_never_seen_estimate():
    """t08 D: listing 100 (10, LONG) gone, 101 kept, a new 200 (10) seen, 1 h apart. Early removal weighted
    W_NEAR 0.8 x 10 = 8; removal rate lam = 10 / (10 x 0.5 h + 10 x 1 h) = 0.667/unit-h; the new listing's
    survival over the gap (1 - e^-0.667) / 0.667 = 0.730, so never-seen = 10 x (1/0.730 - 1) = 3.70:
    sales_est = 11.7. sales_hi = partial + early + ambiguous + ceil(never-seen) = 0 + 10 + 0 + 4 = 14 (was 10)."""
    from goldintel.market.lifecycle import classify_pair
    before = {"bz:100": ("1", 10, 100, "LONG"), "bz:101": ("1", 10, 100, "VERY_LONG")}
    after = {"bz:101": ("1", 10, 100, "VERY_LONG"), "bz:200": ("1", 10, 100, "VERY_LONG")}
    row = dict(zip(FIELDS, classify_pair(before, after, H, commodity=False)["1"]))
    assert row["sales_est"] == pytest.approx(11.7, abs=0.05)
    assert row["sales_hi"] == 14 and row["sales_hi"] >= row["sales_est"]


# ── GB-065 (ENG-011): prior-only demand ──────────────────────────────────────────────────────────
def test_gb065_prior_only_demand_is_none_seen():
    """t08 G: one 1 h pair, no sales. Posterior Gamma(a=0.1, b=0.1 + 1/24 = 0.14167): mean 0.706/day (the prior),
    outside its own 80% range. The middle estimate is the posterior median, 0.000593/0.14167 = 0.004 -> 0.0."""
    from goldintel.market import demand as DM
    rows = [{"day": 100, "pairs": 1, "rough_pairs": 0, "partial": 0, "early": 0, "events": 0, "sales_est": 0.0,
             "span_ms": H, "sales_hi": 0, "sales_lo": 0, "max_gap_ms": H, "cancels": 0, "sold_value": 0}]
    for age in (0, 7, 13):
        d = DM.from_rows(rows, 100 + age)
        assert d["prior_only"] and DM.level(d) == "none seen"
        assert d["lo80"] <= d["units_per_day"] <= d["hi80"]
    d = DM.from_rows(rows, 100)
    assert d["units_per_day"] == 0.0 and d["mean_per_day"] == 0.7
    # with sales seen the label is unchanged: 24 units over 24 h of pairs -> ~24/day
    rows2 = [dict(rows[0], sales_est=24.0, early=24, events=24, span_ms=24 * H, pairs=24, sales_hi=24)]
    d2 = DM.from_rows(rows2, 100)
    assert not d2["prior_only"] and DM.level(d2) == "medium"


# ── GB-142 (ENG-013): gamma quantile for tiny shapes ─────────────────────────────────────────────
def test_gb142_gamma_quantile_small_shape_matches_the_cdf():
    """t05: a = 0.01, p = 0.1: the root is exp((ln 0.1 + lgamma(1.01)) / 0.01) ~ 5.7e-101 and P(a, x) = 0.1
    (the old answer 4.5e-13 had P = 0.757)."""
    from goldintel.market.demand import _gamma_p, gamma_quantile
    x = gamma_quantile(0.01, 0.1)
    assert x == pytest.approx(math.exp((math.log(0.1) + math.lgamma(1.01)) / 0.01), rel=1e-6)
    assert _gamma_p(0.01, x) == pytest.approx(0.1, abs=1e-6)
    for a, p in ((0.03, 0.1), (0.1, 0.1), (0.003, 0.9)):
        assert _gamma_p(a, gamma_quantile(a, p)) == pytest.approx(p, abs=1e-6)
    assert gamma_quantile(0.001, 0.1) == 0.0      # the root (~1e-1000) is below the smallest double


# ── GB-141 (ENG-012): one median convention ─────────────────────────────────────────────────────
def test_gb141_one_median_convention():
    """Interpolated median on an even split, rounded half up: [10, 20] -> 15 (the weighted median said 10);
    101.5 -> 102 and 102.5 -> 103 (banker's rounding gave 102 for both)."""
    from goldintel.market.stats import Listing, median_value, round_half_up, snapshot_stats, weighted_median
    assert weighted_median([10, 20], [1, 1]) == 15
    assert weighted_median([1, 2, 100], [1, 1, 10]) == 100
    assert (round_half_up(101.5), round_half_up(102.5)) == (102, 103)
    assert median_value([102, 103]) == 103 and median_value([101, 102]) == 102
    assert snapshot_stats([Listing(10, 5), Listing(21, 5)]).median_unit == 16      # (10 + 21) / 2 = 15.5 -> 16


# ── GB-066 (ENG-016): your own cheaper auction is not an undercut ──────────────────────────────
def test_gb066_competitors_exclude_your_own_auctions():
    from goldintel.services import _competitor_listings

    class Repo:
        def __init__(self, rows):
            self.rows = rows

        def query(self, sql, args=()):
            return [{"auction_ref": r, "unit_buyout": u, "quantity": q} for r, u, q in self.rows]
    # Blizzard snapshot: your auction bz:1 at 100c x5 is in it; another seller at 110c
    own = [(1, 100, 5), (2, 120, 1)]
    assert _competitor_listings(Repo([("bz:1", 100, 5), ("bz:2", 120, 1), ("bz:9", 110, 3)]), "m", "7", 1, own) \
        == [(110, 3)]
    # addon scan (no auction ids): your units are taken off the listings at your price
    assert _competitor_listings(Repo([("gi:s:1", 100, 7), ("gi:s:2", 110, 3)]), "m", "7", 1, [(77, 100, 5)]) \
        == [(100, 2), (110, 3)]


# ── services on the sample database: GB-170, GB-171, GB-178 ─────────────────────────────────────
@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    sys.path.insert(0, str(ROOT / "tools"))
    from make_sample_db import build
    return build(str(tmp_path_factory.mktemp("s") / "sample.db"))


def test_gb170_ended_auctions_are_not_active(sample):
    """r05: an auction seen 5 days ago with 2 h left must have ended (seen_at + time left < now): status 'ended',
    out of active / undercut / listed value. A fresh one shows the time left NOW (6 h at the save, 1 h ago -> 5 h)."""
    from goldintel.services import Services
    repo = SQLiteRepository(sample)
    svc = Services(repo)
    now = svc.clock()
    svc.clock = lambda: now
    it = repo.one("SELECT CAST(item_key AS INTEGER) i, market_value mv FROM price_daily WHERE market_id=? AND "
                  "instr(item_key,'|')=0 ORDER BY day DESC, units_listed DESC LIMIT 1", (MKT,))
    repo.conn.execute("INSERT INTO character (name, region, faction, realm) VALUES ('Alt Gbone','us','horde','')")
    cid = repo.one("SELECT character_id FROM character WHERE name='Alt Gbone'")["character_id"]
    for aid, seen, left in ((999, now - 5 * DAY_MS, 2 * 3600), (998, now - H, 6 * 3600)):
        repo.conn.execute("INSERT INTO own_auction (character_id, house, market_id, auction_id, item_id, quantity, buyout, "
                          "status, time_left_s, seen_at, unit_price) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                          (cid, "f", MKT, aid, it["i"], 1, int(it["mv"] * 3), 0, left, seen, int(it["mv"] * 3)))
    repo.commit()
    d = svc.my_auctions()
    by = {a["auction_id"]: a for a in d["auctions"]}
    assert by[999]["status"] == "ended" and not by[999]["undercut"] and by[999]["time_left_h"] is None
    assert by[999]["ends_at"] == now - 5 * DAY_MS + 2 * H
    assert by[998]["status"] == "active" and by[998]["time_left_h"] == 5.0 and by[998]["time_left_seen_h"] == 6.0
    active = [a for a in d["auctions"] if a["status"] == "active"]
    assert d["active"] == len(active) and d["ended"] >= 1
    assert d["listed_value"] == sum(a["net"] or 0 for a in active)
    from goldintel import alerts
    assert all(a["auction_id"] != 999 for a in d["auctions"] if a["status"] == "active") and alerts.MAX_AUCTION_MS


def test_gb171_scorecard_survives_a_signal_with_no_later_price(sample):
    """r01: a BUY signal 20 days ago whose item has no daily price after the signal day: 'no data', no crash; the
    price at the horizon never comes from a day before the signal."""
    from goldintel.services import Services
    repo = SQLiteRepository(sample)
    svc = Services(repo)
    now = svc.clock()
    day = now // DAY_MS
    row = repo.one("SELECT item_key, market_value FROM price_daily WHERE market_id=? AND day=? LIMIT 1", (MKT, day - 20))
    k = row["item_key"]
    repo.conn.execute("DELETE FROM price_daily WHERE market_id=? AND item_key=? AND day>?", (MKT, k, day - 20))
    repo.conn.execute("INSERT INTO deal_alert (alert_key, kind, market_id, item_key, title, value, created_at) "
                      "VALUES ('buy:gb171','buy_signal',?,?,'BUY x',?,?)", (MKT, k, int(row["market_value"] * 0.5),
                                                                         now - 20 * DAY_MS))
    repo.commit()
    sc = svc.scorecard(MKT)
    mine = [s for s in sc["signals"] if s["item_key"] == k and s["at"] == now - 20 * DAY_MS]
    assert mine and mine[0]["status"] == "no data"


def test_gb178_my_items_disenchant_uses_the_classic_fallback(sample):
    from goldintel.market.disenchant import DisenchantTable, table_for
    repo = SQLiteRepository(sample)
    repo.conn.execute("DELETE FROM disenchant_band")
    repo.commit()
    assert not DisenchantTable(repo) and table_for(repo)      # no Everloot bands: the Classic table remains
    import inspect

    from goldintel.services import Services
    src = inspect.getsource(Services.my_items)
    assert "table_for(self.repo)" in src and "DisenchantTable(self.repo)" not in src


# ── GB-177 (GAP-005): craft tracker stock when every snapshot predates the craft ────────────────
def test_gb177_open_stock_kept_until_a_snapshot_after_the_craft(tmp_path):
    from goldintel.crafting.tracker import track
    from goldintel.services import Services
    T0 = 1_795_000_000_000
    repo = SQLiteRepository(str(tmp_path / "c.db"))
    repo.upsert_market(cm("us", "pvp", "horde"))
    cid = repo.upsert_character("Me", "us", faction="horde")
    pid = repo.profession_id("Engineering")
    repo.upsert_recipe(recipe_id=3922, name="Bolts", profession_id=pid, reagents=[(2840, 1)], outputs=[(4359, 2, 2)],
                       source="test", verification="confirmed")
    repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (cid, "bags", 2840, 3, T0 - DAY_MS))
    repo.conn.execute("INSERT INTO craft_log VALUES (?,?,?,?,?)", (cid, 3922, 10, T0, "a"))   # 20 bolts
    repo.commit()
    stock = {x["item_id"]: x for x in track(Services(repo, lambda: T0 + DAY_MS), 60)["open"]}
    assert stock[4359]["qty"] == 20                 # the only snapshot is older than the craft: not "0 held"
    repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (cid, "bags", 2840, 1, T0 + H))
    repo.commit()
    stock = {x["item_id"]: x for x in track(Services(repo, lambda: T0 + DAY_MS), 60)["open"]}
    assert 4359 not in stock                        # a newer snapshot without bolts: none held


# ── GB-188 (GAP-012): the budget plan's step limit is reported ──────────────────────────────────
def test_gb188_budget_step_cap_is_reported(monkeypatch):
    import inspect

    from goldintel.crafting import budget
    assert budget.MAX_PLAN_STEPS == 20_000
    src = inspect.getsource(budget)
    assert '"step_capped": step_capped' in src and "while steps < 20_000" not in src


# ── GB-061 / GB-034 (app side): calibration on the learned durations, both C-01 outcomes ────────
def test_gb061_post_time_uses_both_duration_tables_until_confirmed():
    """t08 B: seen with 40 h left -> a 48 h listing posted 8 h before it was seen (the 2/8/24 table said 16 h
    AFTER); 11 h left -> a 12 h listing, 1 h before (was 13 h before); 7.5 h -> 8 h, 0.5 h before."""
    from goldintel.market import calibration as CAL
    durs, src = CAL.candidate_durations(SQLiteRepository())
    assert src == "assumed" and durs == tuple(h * 3600 for h in (2, 8, 12, 24, 48))
    for tl_h, before_h in ((40, 8), (11, 1), (7.5, 0.5), (23.5, 0.5)):
        a = {"first_time_left_s": int(tl_h * 3600), "first_seen": 1_000_000_000}
        assert (a["first_seen"] - CAL._post_time(a, durs)) / H == pytest.approx(before_h)
    # once the client confirmed 2/8/24, only those; more time left than the longest: first seen, never later
    from goldintel.market import durations
    repo = SQLiteRepository()
    durations.import_saved(repo, {1: {"label": 2}, 2: {"label": 8}, 3: {"label": 24}})
    durs, src = CAL.candidate_durations(repo)
    assert src == "client" and durs == (2 * 3600, 8 * 3600, 24 * 3600)
    a = {"first_time_left_s": 40 * 3600, "first_seen": 1_000_000_000}
    assert CAL._post_time(a, durs) == 1_000_000_000


# ── GB-195 (LAST-003): an out-of-order snapshot's sales are not counted twice ───────────────────
def test_gb195_out_of_order_snapshot_is_not_paired_twice():
    """h01: a (0 h) -> b (2 h): 20 units gone, spread over hours 0 and 1. A late c (1 h) is declined by the demand
    pairing; the start-up backfill used to pair it with a and add hour 0's sales again."""
    from goldintel.ingest.service import IngestService
    from goldintel.market import hours
    T0 = 1_795_000_000_000 - (1_795_000_000_000 % H)
    here = cm("us", "pvp", "horde")
    item = 9_400_001
    repo = SQLiteRepository()
    repo.upsert_market(here)
    ing = IngestService(repo, clock=lambda: T0 + 3 * H)

    def snap(t, auctions):
        return ing.import_bytes("blizzard_api", json.dumps({"auctions": [
            {"id": i, "item": {"id": item}, "quantity": q, "unit_price": 100, "time_left": "VERY_LONG"}
            for i, q in auctions]}).encode(), market_id=here.market_id, observed_at=t, scope="commodities")

    def sales():
        out = {}
        for r in repo.query("SELECT day, sales FROM price_hourly WHERE item_key=?", (str(item),)):
            s = struct.unpack("<24f", r["sales"]) if r["sales"] else [0] * 24
            out.update({(r["day"], i): round(s[i], 2) for i in range(24) if s[i]})
        return out
    snap(T0, [(i, 10) for i in range(1, 7)])
    snap(T0 + 2 * H, [(i, 10) for i in range(3, 7)])
    repo.commit()
    first = sales()
    r = snap(T0 + H, [(i, 10) for i in range(2, 7)])
    repo.commit()
    assert repo.one("SELECT sales FROM price_hourly_batch WHERE batch_id=?", (r.batch_id,))["sales"] == 1
    hours.backfill(repo)
    assert sales() == first
    # check-and-mark is one write: a second claim of the same batch adds nothing
    assert hours.add_pair_sales(repo, here.market_id, r.batch_id, T0, T0 + H, {str(item): [99.0]}) == 0


# ── GB-196 (LAST-004): house sizes on finished days ─────────────────────────────────────────────
def test_gb196_house_sizes_ignore_todays_partial_day():
    """s01: two houses that both sell 1,000 units a day; A's data already has 125 units of today (3 h). Over the
    7 finished days both are 1,000/day: ratio 1.0 (it was 0.891 with today's partial day in A's mean)."""
    from goldintel.market.demand import add_rows
    from goldintel.market.shrinkage import _FITS, Shrinker
    now = (1_795_000_000_000 // DAY_MS) * DAY_MS + 3 * H
    today = epoch_day(now)
    a, b = cm("us", "pvp", "horde"), cm("us", "pvp", "alliance")
    repo = SQLiteRepository()
    repo.upsert_market(a)
    repo.upsert_market(b)

    def dem(m, day, sold):
        row = dict.fromkeys(FIELDS, 0)
        row.update(sales_est=float(sold), sales_hi=sold, early=sold, events=max(1, sold), span_ms=24 * H, pairs=24,
                   max_gap_ms=H, sold_value=sold * 100)
        add_rows(repo, m.market_id, day, "own", {"1": [row[f] for f in FIELDS]}, replace=True)
    for d in range(1, 8):
        dem(a, today - d, 1000)
        dem(b, today - d, 1000)
    dem(a, today, 125)
    repo.commit()
    _FITS.clear()
    s = Shrinker(repo, a.market_id, now).house_sizes()
    assert s[a.market_id] == pytest.approx(1000) and s[b.market_id] == pytest.approx(1000)


# ── GB-193 (LAST-002): dips on 5-6 days of a steady decline ─────────────────────────────────────
def _day(repo, key, d, value, units=50):
    repo.save_price_daily({"market_id": MKT, "item_key": str(key), "day": d, "min_unit": value, "p10_unit": value,
                           "median_unit": value, "mean_unit": value, "max_unit": value, "market_value": value,
                           "units_listed": units, "listings": 6, "snapshots": 20, "outliers_removed": 0,
                           "sources": "blizzard_api", "confidence": 0.8, "computed_at": 1})


@pytest.mark.parametrize("n,step", [(5, 0.04), (6, 0.03)])
def test_gb193_steady_short_decline_is_not_a_dip(n, step):
    """w02: 1000c falling 3-4% a day for 5-6 days, then one more step today. The slope of ln(price) is ln(1-step)
    a day (-0.0305 for 3%): about -60% a month, with no noise (t << -2): a structural decline, not a dip."""
    from goldintel.market.history import HistoryService
    from goldintel.market.watch import dips
    repo = SQLiteRepository()
    repo.upsert_market(cm("us", "pvp", "horde"))
    now = 1_795_000_000_000
    today = epoch_day(now)
    vals = [round(1000 * (1 - step) ** i) for i in range(n + 1)]
    for i, v in enumerate(vals):
        _day(repo, 1, today - n + i, v)
    repo.commit()
    out = dips(repo, HistoryService(repo), MKT, now)
    assert not [x for x in out["items"] if x["item_key"] == "1"]
    dec = [x for x in out["declining"] if x["item_key"] == "1"]
    assert dec and "steady fall" in dec[0]["decline_why"][0]


def test_gb193_short_decline_test_needs_a_clear_slope():
    from goldintel.market.watch import _short_decline
    flat = [(d, math.log(1000 * (1.02 if d % 2 else 0.98))) for d in range(6)]
    assert _short_decline(flat) is None
    steep = [(d, math.log(1000 * 0.97 ** d)) for d in range(6)]
    assert _short_decline(steep) == pytest.approx(0.97 ** 30 - 1, rel=1e-6)


# ── GB-194 (LAST-001): shortage watch scopes ────────────────────────────────────────────────────
def test_gb194_one_source_family_and_stale_scopes_unknown():
    """w01: a Blizzard commodities snapshot and a newer addon full scan of the same house: only the newest family
    counts (no double 'listed now'). A Blizzard scope 13 h staler than the other: its items unknown, not 0."""
    from goldintel.ingest.service import IngestService
    from goldintel.market.watch import _scope_batches
    now = 1_795_000_000_000
    here = cm("us", "pvp", "horde")

    def snap(ing, source, t, auctions, scope):
        ing.import_bytes(source, json.dumps({"auctions": [
            {"id": i, "item": {"id": item}, "quantity": q, "unit_price": 100, "time_left": "VERY_LONG"}
            for i, item, q in auctions]}).encode(), market_id=here.market_id, observed_at=t, scope=scope,
            parser="blizzard_api")
    repo = SQLiteRepository()
    repo.upsert_market(here)
    ing = IngestService(repo, clock=lambda: now)
    snap(ing, "blizzard_api", now - H, [(901, 9_400_001, 15)], "commodities")
    snap(ing, "addon", now - H // 2, [(991, 9_400_001, 15)], "all")
    use, stale = _scope_batches(repo, here.market_id, now)
    assert [b["scope"] for b in use] == ["all"] and stale == []
    repo = SQLiteRepository()
    repo.upsert_market(here)
    ing = IngestService(repo, clock=lambda: now)
    snap(ing, "blizzard_api", now - 17 * H, [(1, 9_400_001, 50)], "commodities")
    snap(ing, "blizzard_api", now - 4 * H, [(2, 9_400_002, 50)], "items")
    use, stale = _scope_batches(repo, here.market_id, now)
    assert [b["scope"] for b in use] == ["items"] and [b["scope"] for b in stale] == ["commodities"]


# ── GB-100 / GB-198: hour of day in the game file and :30 zones ─────────────────────────────────
def test_gb100_system_local_time_is_dst_aware(monkeypatch):
    """The in-game profile's zone follows daylight saving like the dashboard's IANA zone: 18:00 UTC on
    2026-10-20 is 14:00 in New York (EDT), 2026-11-20 13:00 (EST); one fixed offset got one of them wrong."""
    import datetime as dt
    import time

    from goldintel.market.hours import SYSTEM_LOCAL, tz_from
    if not hasattr(time, "tzset"):
        pytest.skip("no tzset")
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    try:
        tz, _ = tz_from(SYSTEM_LOCAL, None)
        oct_ = dt.datetime(2026, 10, 20, 18, tzinfo=dt.timezone.utc).timestamp()
        nov = dt.datetime(2026, 11, 20, 18, tzinfo=dt.timezone.utc).timestamp()
        assert dt.datetime.fromtimestamp(oct_, tz).hour == 14 and dt.datetime.fromtimestamp(nov, tz).hour == 13
        from goldintel.companion.ingame.intel import _tz
        assert _tz()[0] == "America/New_York"
    finally:
        monkeypatch.delenv("TZ")
        time.tzset()


def test_gb198_half_hour_zones_label_the_bucket_minute():
    """h02: in Asia/Kolkata (UTC+5:30) the UTC slot 00:00-01:00 is 05:30-06:30 local: bucket 5 starts at :30."""
    from goldintel.market.hours import slot_minute, tz_from
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo("Asia/Kolkata")
    except Exception:  # noqa: BLE001 - Windows without the tzdata package
        pytest.skip("no IANA time-zone data (pip install tzdata)")
    now = 20775 * DAY_MS
    assert slot_minute(tz_from("Asia/Kolkata", None)[0], now) == 30
    assert slot_minute(tz_from("Asia/Kathmandu", None)[0], now) == 45
    assert slot_minute(tz_from(None, 330)[0], now) == 30
    assert slot_minute(tz_from("Europe/Berlin", None)[0], now) == 0


# ── GB-168 (GAP-003): advisor grounding on money fields, relative slack ─────────────────────────
def test_gb168_counts_days_and_ids_do_not_ground_money():
    """g05: no money in the tool result (counts, days, an item id): '1g', '2g', '5s', '15g' are all unverified."""
    from goldintel.advisor.advisor import ground, tool_numbers
    results = [{"opportunities": [], "evaluated": 412, "days_of_history": 30, "item_key": "14047", "limit": 5,
                "item_id": 14047}]
    text, bad = ground("Buy Runecloth at 1g and sell at 2g for 1g profit each. Thorium is 5s cheaper. "
                       "Expect 15g a day.", results)
    assert set(bad) == {"1g", "2g", "5s", "15g"}
    assert tool_numbers(results) == set()
    # a money field grounds its rounded display within 10% of the value: 123,456c -> '12g' (2.8% off) ...
    assert ground("Roughly 12g profit.", [{"profit": 123_456}])[1] == []
    # ... but not a whole-gold amount 80% away from it: 1g vs 1c..1g 99s 99c used to pass
    assert ground("About 1g each.", [{"market_value": 19_999}])[1] == ["1g"]
    assert ground("About 2g each.", [{"market_value": 19_999}])[1] == []


# ── GB-067 (APP-012): editable money defaults round-trip exactly ─────────────────────────────────
def test_gb067_editable_money_defaults_round_trip():
    import re
    import shutil
    import subprocess
    js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert "value: moneyText(" not in js                 # every editable default writes the exact amount
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    fns = "".join(re.search(rf"function {n}\(.*?\n}}\n", js, re.S).group(0) for n in ("fmtGold", "parseMoney"))
    code = fns + "console.log(JSON.stringify([12345, 1234567, 1, 100, 10000, 999999].map((c) => parseMoney(fmtGold(c)))));"
    out = subprocess.run([node, "-e", code], capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == [12345, 1234567, 1, 100, 10000, 999999]


# ── GB-095 (DB-012): leveling "have" is the selected character's ────────────────────────────────
def test_gb095_leveling_have_filters_by_character():
    import inspect

    from goldintel.services import Services
    src = inspect.getsource(Services.leveling)
    assert "WHERE s.character_id=?" in src and "(character_id, character_id)" in src


# ── GB-174 (SVC-008): deposits on swing, DE finder, vendor flips and the shopping list ──────────
def test_gb174_ah_deposit_helper_and_pages_state_it():
    from goldintel.market.expiry import DepositRisk
    from goldintel.services import DEPOSIT_NOTE, _ah_deposit
    repo = SQLiteRepository()
    d = _ah_deposit(DepositRisk(repo, 10 ** 12), MKT, "123", 5, {"units_per_day": 10, "sizing_per_day": 5})
    assert d["deposit_cost"] is None and d["deposit_basis"].startswith("deposits not included")
    # with a sale-mail deposit (20c for 4 units = 5c each) and your own outcomes p = 0.5 (5 sold, 5 expired):
    # deposit for 8 units = ceil(5 x 8) = 40c; expected expiries before a sale (stop after 3) = sum_{k=1..3} 0.5^k
    # = 0.875; cost = round(40 x 0.875) = 35c
    repo.conn.execute("INSERT INTO character (character_id, name, region) VALUES (1, 'T', 'us')")
    repo.conn.execute("INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, quantity, gross, "
                      "deposit, fingerprint) VALUES (1, 'sale', 1, ?, 123, 4, 400, 20, 'f1')", (MKT,))
    for i in range(10):
        repo.conn.execute("INSERT INTO own_auction_track (auction_id, character_id, house, market_id, item_id, quantity, "
                          "buyout, first_seen, last_seen, updated_at, outcome, outcome_at) VALUES (?,1,'f',?,123,1,100,1,1,1,?,?)",
                          (i + 1, MKT, "sold" if i < 5 else "expired", 10 ** 12 - H))
    repo.commit()
    d = _ah_deposit(DepositRisk(repo, 10 ** 12), MKT, "123", 8, {"units_per_day": 10, "sizing_per_day": 5})
    assert d["deposit_cost"] == 35
    assert "deposit" in DEPOSIT_NOTE
    import inspect

    from goldintel.services import Services
    for fn in (Services.swing, Services.vendor_flips, Services.shopping_list):
        assert "_ah_deposit(" in inspect.getsource(fn)
    assert "deposits not included" in inspect.getsource(Services.disenchant_finder)


# ── GB-175 (GAP-009): the replay's candidates come from before each day ─────────────────────────
def test_gb175_replay_candidates_ranked_before_the_day(tmp_path, monkeypatch):
    """REPLAY_ITEMS = 1: 'early' was the most-listed item 60-120 days ago, 'late' only in the last 20 days. Ranking
    by today's listings (the old pool) replayed 'late' only; ranking each week by the 30 days before it replays
    both (each in its own weeks)."""
    from goldintel.flipping import scorecard
    from goldintel.services import Services
    monkeypatch.setattr(scorecard, "REPLAY_ITEMS", 1)
    repo = SQLiteRepository(str(tmp_path / "r.db"))
    repo.upsert_market(cm("us", "pvp", "horde"))
    now = 1_795_000_000_000
    today = now // DAY_MS
    for d in range(today - 130, today + 1):
        _day(repo, "1", d, 1000, units=500 if d < today - 60 else 5)       # early
        _day(repo, "2", d, 1000, units=500 if d > today - 20 else 5)       # late
    repo.commit()
    out = scorecard.replay(Services(repo, lambda: now), MKT, 7, 0.05)
    assert out["items"] == 2
