"""The advisor's tools over Umbral Market, Forever AH and the current listings (advisor/tools.py): read the stored
downloads only, carry the credits, and report what is missing instead of pricing it."""
from __future__ import annotations

import pytest

from goldintel.advisor.eval.fixture import build_eval_db
from goldintel.advisor.tools import ToolInputError, build_tools, validate_args
from goldintel.db.repository import SQLiteRepository
from goldintel.services import Services
from goldintel.sources import forever_ah as fa


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    info = build_eval_db(str(tmp_path_factory.mktemp("advsrc") / "e.db"))
    s = Services(SQLiteRepository(info["path"]), lambda: info["clock"])
    yield s, info
    s.repo.close()


def _item_with_listings(s, m):
    r = s.repo.one("SELECT item_key FROM price_daily WHERE market_id=? AND item_key GLOB '[0-9]*' "
                   "ORDER BY day DESC, units_listed DESC LIMIT 1", (m,))
    return r["item_key"]


def test_the_shopping_list_walks_the_listings_and_reports_a_shortfall(env):
    s, info = env
    t = build_tools(s, None, None, "balanced")
    m = s.default_market()
    key = _item_with_listings(s, m)
    lv = s.item_detail(m, key, days=1)["listings"]
    units = sum(x["quantity"] for x in lv)
    first = lv[0]
    out = t["price_shopping_list"].fn(items=[{"item": key, "qty": 1}, {"item": key, "qty": units + 5},
                                             {"item": "no such thing at all", "qty": 2}])
    one, big, none = out["lines"]
    assert one["cost"] == first["unit"] and one["priced_units"] == 1 and one["dearest_unit"] == first["unit"]
    assert big["priced_units"] == units and "the other 5 have no price" in big["missing"]
    assert big["cost"] == sum(x["unit"] * x["quantity"] for x in lv)
    assert "missing" in none and out["complete"] is False
    assert out["total_priced"] == one["cost"] + big["cost"]
    assert "data_age" in one                                     # every priced line says how old its scan is


def test_the_list_argument_is_validated():
    from goldintel.advisor.tools import Tool
    tool = Tool("price_shopping_list", "", {"items": {"type": "array", "maxItems": 3, "items": {"type": "object"}}},
                lambda items: items, ["items"])
    assert validate_args(tool, {"items": "Linen Cloth:20, Silk Cloth:5"})["items"] == [
        {"item": "Linen Cloth", "qty": 20}, {"item": "Silk Cloth", "qty": 5}]
    assert validate_args(tool, {"items": [{"item": 2589, "qty": "4"}]})["items"] == [{"item": "2589", "qty": 4}]
    for bad in ([{"item": "x", "qty": 0}], [{"item": "", "qty": 1}], [{"qty": 1}], ["x"], 5, [{"item": "x", "qty": True}]):
        with pytest.raises(ToolInputError):
            validate_args(tool, {"items": bad})


def test_sources_off_say_so_and_request_nothing(env, monkeypatch):
    s, info = env
    monkeypatch.setattr(fa.Client, "get", lambda *a, **k: pytest.fail("no request from an advisor tool"))
    t = build_tools(s, None, None, "balanced")
    assert "Forever AH is off" in t["get_deals_and_movers"].fn()["missing"]
    out = t["get_item_across_houses"].fn(item=_item_with_listings(s, s.default_market()))
    assert out["houses"] == [] and "missing" in out and out["credits"] == []


def test_stored_umbral_and_forever_ah_rows_are_read_with_credits(env):
    s, info = env
    m = s.default_market()
    now = info["clock"]
    key = _item_with_listings(s, m)
    s.repo.conn.execute("INSERT OR REPLACE INTO umbral_item (market_id, item_id, minp, mkt, med, qty, n, chg24, "
                        "sold_per_day, scanned_at, fetched_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (m, int(key), 100, 120, 130, 50, 9, 2.0, 7.5, now - 60_000, now))
    s.repo.conn.execute("INSERT OR REPLACE INTO foreverah_item (market_id, item_id, min_unit, p10_unit, median_unit, "
                        "quantity, median_chg, snapshot_at, fetched_at) VALUES (?,?,?,?,?,?,?,?,?)",
                        (m, int(key), 100, 115, 140, 48, 30.0, now - 60_000, now))
    s.repo.conn.execute("INSERT INTO foreverah_deal (market_id, mode, item_id, quantity, unit_buyout, market_value, seq, "
                        "snapshot_at, fetched_at) VALUES (?,?,?,?,?,?,?,?,?)", (m, "market", int(key), 3, 50, 120, 0, now - 60_000, now))
    s.repo.set_setting(fa.SETTING, True)
    s.repo.commit()
    try:
        t = build_tools(s, m, None, "balanced")
        out = t["get_item_across_houses"].fn(item=key)
        h = out["houses"][0]
        assert (h["lowest"], h["market_value"], h["forever_ah"]["p10"]) == (100, 120, 115)
        assert h["forever_ah"]["vs_umbral"]["agree"] is True
        assert [c["text"] for c in out["credits"]] == ["Data by Umbral Market", fa.CREDIT["text"]]
        d = t["get_deals_and_movers"].fn(kind="deals_market")
        cut = d["cut"]
        assert d["deals"][0]["net_unit"] == int(120 * (1 - cut)) - 50 and d["credits"][0]["url"] == fa.HOME
        mv = t["get_deals_and_movers"].fn(kind="movers")
        assert [r["item_id"] for r in mv["risers"]] == [int(key)]
    finally:
        s.repo.set_setting(fa.SETTING, False)
        s.repo.conn.execute("DELETE FROM umbral_item")
        s.repo.conn.execute("DELETE FROM foreverah_item")
        s.repo.conn.execute("DELETE FROM foreverah_deal")
        s.repo.commit()
