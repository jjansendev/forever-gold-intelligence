"""GI-065 (INT-016): items worth less than 1c a unit. A stack's exact buyout total is kept (stack_buyout) beside
its whole-copper unit, and prices are fractional copper internally: 200 units for 37c is 0.185c a unit, not a
rejected row (unit 0), not 1c, not 0 in a quote, a flip or a crafting cost. Rows stored before carry
stack_buyout = unit x quantity, so they read exactly as before. Whole copper only for display / the addon."""
from pathlib import Path

import pytest

from goldintel.companion import datafile
from goldintel.companion.importer import import_export
from goldintel.crafting.profit import calculate
from goldintel.crafting.valuation import BuyQuoteProvider, PricePoint
from goldintel.db.repository import SQLiteRepository
from goldintel.fees import FeeModel
from goldintel.market.history import HistoryService
from goldintel.market.stats import Listing, snapshot_stats
from goldintel.models import Output, Recipe, Reagent, exact_unit, unit_from_total

FIX = (Path(__file__).parent / "fixtures" / "GoldIntel_sample.lua").read_text()
T = 1795001000
HORDE = "forever.us.pvp.horde"
TINY = 9000001
# 200 for 37c, 100 for 20c, 300 for 60c, 200 for 40c: 800 units, 157c in all
STACKS = [(200, 37), (100, 20), (300, 60), (200, 40)]


def tiny_file():
    rows = "".join(f'\t\t\t\t"{TINY},{q},{c},0,1,1,",\n' for q, c in STACKS)
    start = FIX.index('\t\t\t\t"9000001,20,2000,1500,1,1,"')
    end = FIX.index('\t\t\t\t"garbage-row"')
    return FIX[:start] + rows + FIX[end:]


@pytest.fixture
def repo(tmp_path):
    r = SQLiteRepository(str(tmp_path / "s.db"))
    rep = import_export(r, tiny_file().encode())
    assert rep.scans_imported == 1
    yield r
    r.close()


def test_gi065_units_and_totals():
    assert unit_from_total(37, 200) == 1 and unit_from_total(150, 200) == 1 and unit_from_total(45, 10) == 4
    assert unit_from_total(0, 5) is None and unit_from_total(None, 5) is None
    assert exact_unit(1, 37, 200) == pytest.approx(0.185)
    assert exact_unit(4, 45, 10) == pytest.approx(4.5)
    # a row stored before GI-065: stack_buyout = unit x quantity, read exactly as before (an int)
    assert exact_unit(120, 2400, 20) == 120 and isinstance(exact_unit(120, 2400, 20), int)
    assert exact_unit(120, None, 20) == 120 and exact_unit(None, 5, 5) is None


def test_gi065_tiny_stacks_are_stored_with_their_exact_totals(repo):
    rows = repo.query("SELECT quantity, unit_buyout, stack_buyout FROM auction_observation WHERE item_id=? "
                      "ORDER BY quantity, stack_buyout", (TINY,))
    assert [(r["quantity"], r["unit_buyout"], r["stack_buyout"]) for r in rows] == \
        [(100, 1, 20), (200, 1, 37), (200, 1, 40), (300, 1, 60)]
    assert repo.one("SELECT COUNT(*) n FROM ingest_rejection")["n"] == 0      # nothing rejected (was: unit 0)


def test_gi065_stats_keep_sub_copper():
    st = snapshot_stats([Listing(37 / 200, 200), Listing(0.2, 100), Listing(0.2, 300), Listing(0.2, 200)])
    # cheapest 15% of 800 units = 120 units, all at 0.185c
    assert st.market_value == pytest.approx(0.185)
    assert st.min_unit == pytest.approx(0.185) and 0 < st.median_unit < 1 and 0 < st.mean_unit < 1
    assert st.mean_unit == pytest.approx(157 / 800, abs=1e-4)
    # whole-copper prices are unchanged
    old = snapshot_stats([Listing(100, 5), Listing(110, 5), Listing(120, 5)])
    assert (old.market_value, old.min_unit, old.median_unit) == (100, 100, 110)
    assert all(isinstance(x, int) for x in (old.market_value, old.min_unit, old.median_unit, old.mean_unit))


def test_gi065_live_price_rollup_and_buy_quote(repo):
    h = HistoryService(repo)
    now = T * 1000 + 60_000
    pv = h.live_price(HORDE, str(TINY), now)
    assert pv.value == pytest.approx(0.185)                 # was 1c (floored unit 0 rejected / 1c rows)
    row = h.rollup_day(HORDE, str(TINY), (T * 1000) // 86_400_000)
    assert row["market_value"] == pytest.approx(0.185)
    assert repo.one("SELECT market_value FROM price_daily WHERE item_key=?", (str(TINY),))["market_value"] \
        == pytest.approx(0.185)
    q = BuyQuoteProvider(h, HORDE, now).price(TINY)
    assert q is not None and q.value == pytest.approx(0.185)   # int() used to make it 0c (free)


def test_gi065_crafting_cost_is_fractional(repo):
    h = HistoryService(repo)
    now = T * 1000 + 60_000
    rc = Recipe(9_100_001, "Tiny thing", "Engineering", (Reagent(TINY, 10),), (Output(9000002, 1, 1),),
                source="test", verification="confirmed")

    class Out:
        def price(self, item_id, variant=None):
            return PricePoint(100, "user", "user", None, 1.0)
    res = calculate(rc, reagent_prices=BuyQuoteProvider(h, HORDE, now), output_prices=Out(),
                    fee_model=FeeModel(), house_type="faction")
    assert res.material_cost == pytest.approx(1.85)             # 10 x 0.185c: not 0c, not 10c


def test_gi065_ah_to_vendor_flip_counts_the_real_cost(repo):
    from goldintel.services import Services
    repo.conn.execute("UPDATE item SET vendor_sell=1 WHERE item_id=?", (TINY,))
    repo.commit()
    svc = Services(repo, clock=lambda: T * 1000 + 60_000)
    out = svc.vendor_flips_both(HORDE)["ah_to_vendor"]
    a = next(x for x in out if x["item_id"] == TINY)       # was: no flip (1c unit = 1c vendor price)
    assert a["units"] == 800 and a["cost"] == pytest.approx(157)
    assert a["profit"] == pytest.approx(800 - 157)
    assert a["cheapest"] == pytest.approx(0.185)


def test_gi065_addon_output_rounds_to_whole_copper():
    assert datafile._n(0.185) == "1" and datafile._n(None) == "" and datafile._n(120) == "120"
    assert datafile._n(4.6) == "5" and datafile._n(0) == "0"


def test_gi065_validation_still_rejects_a_non_positive_total():
    from goldintel.ingest.service import validate
    from goldintel.models import ObservationIn
    assert validate(ObservationIn(1, 200, 1, "r", buyout_total=37)) is None
    assert validate(ObservationIn(1, 200, 1, "r", buyout_total=0)) == "stack buyout must be positive"
