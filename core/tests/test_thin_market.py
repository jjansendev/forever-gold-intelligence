"""Thin-market and single-price proxies (market/analysis.py book_proxies / book_flags). SYNTHETIC listings.

Sellers are not in Blizzard's data: the proxies read prices and units only and say so."""
import json

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.market import analysis as an
from goldintel.market.history import HistoryService
from goldintel.market.stats import Listing
from goldintel.markets import canonical_market as cm

NOW = 1_795_000_000_000
H = 3_600_000
HERE = cm("us", "pvp", "horde")
M = HERE.market_id


def _book(*rows):
    return [Listing(unit, qty, 1) for unit, qty in rows]


def test_spread_book_raises_nothing():
    b = an.book_proxies(_book((100, 10), (101, 12), (103, 9), (105, 11), (110, 8)), sales_per_day=20)
    assert b["price_points"] == 5 and b["units"] == 50 and b["price_point_concentration"] == 0.24
    assert not (b["concentrated"] or b["single_price_wall"] or b["thin_market"])
    assert b["cover_days"] == 2.5 and b["proxy"] and "sellers are not identifiable" in b["note"]
    assert an.book_flags(b) == []


def test_few_price_points_and_empty_book():
    b = an.book_proxies(_book((100, 3), (120, 2)))
    assert b["few_price_points"] and b["thin_market"] and b["cover_days"] is None      # sales unknown: no cover
    assert [f.code for f in an.book_flags(b)] == ["few_price_points"]
    assert an.book_proxies([]) == {} and an.book_flags({}) == []
    assert an.book_proxies(_book((0, 5))) == {}                                         # nothing priced


def test_thin_relative_to_sales():
    b = an.book_proxies(_book((100, 2), (101, 2), (102, 2), (103, 2)), sales_per_day=40)
    assert b["thin_vs_sales"] and b["thin_market"] and b["cover_days"] == 0.2
    assert "thin_vs_sales" in [f.code for f in an.book_flags(b)]
    # sales unknown or zero is never read as "sells nothing" or "sells a lot": no verdict
    for s in (None, 0):
        assert not an.book_proxies(_book((100, 2), (101, 2), (102, 2), (103, 2)), sales_per_day=s)["thin_vs_sales"]


def test_single_price_wall_and_concentration_are_labelled_proxies():
    wall = an.book_proxies(_book((100, 5), (105, 200), (110, 20), (120, 10)), sales_per_day=50)
    assert wall["single_price_wall"] and wall["top_price"] == 105 and wall["top_units"] == 200
    assert wall["wall_cover_days"] == 4.0 and not wall["top_is_floor"]
    flags = an.book_flags(wall)
    assert [f.code for f in flags] == ["single_price_wall"]
    assert "proxy" in flags[0].detail.lower() and "sellers are not in Blizzard's data" in flags[0].detail
    # the same share, but it sells through in under a day: concentration only, no wall
    quick = an.book_proxies(_book((100, 5), (105, 200), (110, 20), (120, 10)), sales_per_day=500)
    assert not quick["single_price_wall"] and quick["concentrated"]
    f = an.book_flags(quick)
    assert "price_point_concentration" in [x.code for x in f]
    assert "proxy for one seller" in next(x.detail for x in f if x.code == "price_point_concentration")
    # sales unknown: the wall is flagged on the share alone and says the rate is unknown
    unk = an.book_proxies(_book((100, 5), (105, 200), (110, 20), (120, 10)))
    assert unk["single_price_wall"] and unk["wall_cover_days"] is None
    assert "sales rate unknown" in an.book_flags(unk)[0].detail
    # many small listings at one price by "different sellers" look the same: the units are summed per price
    many = an.book_proxies([Listing(105, 1, 1)] * 30 + _book((110, 5), (111, 5)))
    assert many["price_point_concentration"] == 0.75 and many["top_units"] == 30
    # a book with a single price is "few price points", not a wall against anything
    one = an.book_proxies(_book((105, 200)))
    assert not one["single_price_wall"] and not one["concentrated"] and one["few_price_points"]


def test_item_analysis_carries_the_proxies_without_changing_thin_market():
    repo = SQLiteRepository()
    repo.upsert_market(HERE)
    ing = IngestService(repo)
    WALL, SPREAD = 9_810_001, 9_810_002
    aucs = [{"id": 1, "item": {"id": WALL}, "quantity": 5, "unit_price": 1000, "time_left": "LONG"},
            {"id": 2, "item": {"id": WALL}, "quantity": 200, "unit_price": 1050, "time_left": "LONG"},
            {"id": 3, "item": {"id": WALL}, "quantity": 20, "unit_price": 1100, "time_left": "LONG"},
            {"id": 4, "item": {"id": WALL}, "quantity": 10, "unit_price": 1200, "time_left": "LONG"}]
    aucs += [{"id": 10 + i, "item": {"id": SPREAD}, "quantity": 10, "unit_price": 1000 + 10 * i, "time_left": "LONG"}
             for i in range(6)]
    ing.import_bytes("blizzard_api", json.dumps({"auctions": aucs}).encode(), market_id=M, observed_at=NOW - H,
                     scope="commodities")
    repo.commit()
    h = HistoryService(repo)
    an.invalidate()
    a = an.analyse_item(repo, h, M, str(WALL), NOW)
    codes = [f.code for f in a.flags]
    assert a.live and a.book["single_price_wall"] and a.book["top_price"] == 1050 and "single_price_wall" in codes
    assert "thin_market" not in codes                       # the existing flag's rule (units / listings) is unchanged
    assert a.to_dict()["book"]["price_point_concentration"] == round(200 / 235, 3)
    b = an.analyse_item(repo, h, M, str(SPREAD), NOW)
    assert b.book["price_points"] == 6 and not b.book["single_price_wall"] and not b.book["concentrated"]
    assert not {"single_price_wall", "price_point_concentration", "few_price_points"} & {f.code for f in b.flags}
    # the uncached reference computes the same proxies
    ref = an._analyse_item(repo, h, M, str(WALL), NOW)
    assert ref.book == a.book and [f.code for f in ref.flags] == codes
