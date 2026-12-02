"""The dashboard's item tooltip endpoint (GET /api/item-tip/<key>, services/itemtip.py), user request
2026-12-02 ("items display tooltips both in the app and in game"). Every number is checked against the
service it comes from (the shared sell quote, the item analysis, the buy quotes of a recipe's materials,
the newest inventory snapshot), and it must stay light: no page computation. SYNTHETIC ids and prices."""
import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from make_sample_db import build as make_db  # noqa: E402

from goldintel.api.server import App  # noqa: E402
from goldintel.market.analysis import analyse_item  # noqa: E402
from goldintel.market.quote import TrustModel  # noqa: E402
from goldintel.services import itemtip  # noqa: E402

M = "forever.us.pvp.horde"


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    a = App(make_db(str(tmp_path_factory.mktemp("tip") / "sample.db")))
    itemtip._forget_all()
    return a


def tip(app, key, market=M):
    return app.dispatch("GET", "/api/item-tip/" + key, {"market": market}, b"")


def test_market_lines_are_the_shared_numbers(app):
    s = app.services()
    t = tip(app, "9000001")
    q = s.sell_quote(M, "9000001")
    a = analyse_item(s.repo, s.h, M, "9000001", s.clock(), "Test Ore")
    assert t["name"] == "Test Ore" and t["quality"] == 1 and t["quality_name"] == "Common" and t["type"] == "Trade Goods"
    assert t["resale"] == q.value and t["resale_quote"]["conf"] == q.confidence and t["resale_quote"]["basis"] == q.basis
    assert t["median"] == a.hist_median_30d
    assert t["trend_7d"] == a.trends["7d"] and t["trend_30d"] == a.trends["30d"]
    assert t["sales_per_day"] == a.demand["units_per_day"]
    assert t["stack"] == 20 and t["vendor_sell"] == 5
    assert t["disenchant"] == {"can": False}                    # trade goods can't be disenchanted
    assert t["held"]["units"] == 40                              # the sample's one snapshot


def test_crafted_from_cost_is_the_cheapest_way_to_buy_the_materials(app):
    s = app.services()
    tm = TrustModel(s.repo, s.h, M, s.clock())
    bar = tip(app, "9000002")                                    # Smelt Test Bar: 2 x Test Ore
    assert bar["craft"] == {"cost": 2 * tm.buy_price("9000001").value, "recipe": "Smelt Test Bar"}
    pot = tip(app, "9000006")                                    # 2 x Sample Herb + 1 x Sample Vial (vendor 20c, AH 15c)
    vial = min(tm.buy_price("9000003").value, 20)
    assert pot["craft"]["cost"] == 2 * tm.buy_price("9000005").value + vial
    assert tip(app, "9000001")["craft"] is None                  # nothing makes ore


def test_gear_shows_slot_type_and_stats_from_the_catalogue_and_from_the_game(app):
    s = app.services()
    repo = s.repo
    repo.conn.execute("INSERT OR REPLACE INTO catalog_item (item_id, name, sell, quality, item_level, class_id, subclass_id, "
                      "inv_type, req_level, armor, stats, dmg_min, dmg_max, speed_ms, random_stats) VALUES "
                      "(9000009, 'Sample Sword', 56250, 3, 40, 2, 7, 13, 35, NULL, ?, 30, 56, 2000, 0)",
                      (json.dumps({"base": {"str": 7, "sta": 5}}),))
    repo.commit()
    itemtip._forget_all()
    t = tip(app, "9000009")
    assert t["type"] == "Weapon" and t["subtype"] == "One-handed sword" and t["slot"] == "One-Hand"
    assert ["Strength", 7] in t["stats"] and ["Stamina", 5] in t["stats"]
    assert t["dps"] == round((30 + 56) / 2 / 2.0, 2)
    assert t["disenchant"]["can"] is True                        # a rare weapon can be
    # the game's own reading of a random-suffix variant wins over the catalogue
    repo.conn.execute("INSERT OR REPLACE INTO item_link_stats VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      ("9000009:1203:", 9000009, 1203, None, json.dumps({"ITEM_MOD_AGILITY_SHORT": 9}), None,
                       30, 56, 2.0, 13, 2, 7, 35, 3, 40, int(time.time() * 1000)))
    repo.commit()
    v = tip(app, "9000009|sfx:1203")
    assert ["Agility", 9] in v["stats"] and not any(x[0] == "Strength" for x in v["stats"])


def test_unknown_item_still_answers(app):
    t = tip(app, "9999999")
    assert t["item_id"] == 9999999 and t["resale"] is None and t["held"] == {"units": 0, "here": 0}


def test_bad_keys_are_refused(app):
    from goldintel.api.server import ApiError
    with pytest.raises(ApiError):
        app.dispatch("GET", "/api/item-tip/abc", {"market": M}, b"")


@pytest.mark.perf
def test_it_is_light_and_kept(app):
    itemtip._forget_all()
    t0 = time.perf_counter()
    for k in ("9000001", "9000002", "9000005", "9000006", "9000009"):
        tip(app, k)
    first = (time.perf_counter() - t0) / 5
    t0 = time.perf_counter()
    for _ in range(20):
        tip(app, "9000006")
    again = (time.perf_counter() - t0) / 20
    assert first < 0.5, f"{first * 1000:.0f} ms per item"
    assert again < 0.02, f"kept answers: {again * 1000:.1f} ms"


def test_briefing_names_the_items_of_each_line(app):
    """The briefing's lines carry the items they name (line_items), so the page can make each name a tooltip
    anchor without changing the text."""
    b = app.dispatch("GET", "/api/briefing", {"market": M}, b"")
    assert len(b["line_items"]) == len(b["lines"])
    named = 0
    for line, items in zip(b["lines"], b["line_items"]):
        for it in items:
            assert it["name"] in line and str(it["key"]).split("|")[0].isdigit()
            named += 1
    assert named >= 1, b["lines"]
