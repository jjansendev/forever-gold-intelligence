"""Posting rules: validation, layering, the price decision (mirrors the addon) and the data file."""
import json

import pytest

from goldintel import posting


def test_defaults_and_layers():
    r = posting.validate({"classes": {"4": {"mode": "undercut", "dur": 3}}, "items": {"2589": {"min_c": 120, "keep": 5}}})
    assert r["default"] == posting.DEFAULT
    assert posting.resolve(r, 2589, 7) == {**posting.DEFAULT, "min_c": 120, "keep": 5}
    assert posting.resolve(r, 6000, 4)["mode"] == "undercut" and posting.resolve(r, 6000, 4)["dur"] == 3


@pytest.mark.parametrize("bad", [{"default": {"min": 0}}, {"default": {"mode": "dump"}}, {"default": {"dur": 4}},
                                 {"default": {"min": 200, "max": 100}}, {"items": {"1": {"min_c": -5}}}])
def test_rejects_bad_rules(bad):
    with pytest.raises(ValueError):
        posting.validate(bad)


def test_price_decision_matches_the_addon():
    d = posting.DEFAULT
    assert posting.price(d, 130, 110) == {"action": "post", "price": 110, "why": "matches the cheapest listing"}
    assert posting.price(d, 130, 50)["action"] == "hold"                       # under 70% of 130
    assert posting.price({**d, "below": "min"}, 130, 50)["price"] == 91
    assert posting.price(d, 5200, None)["price"] == 5200                        # nobody else: normal
    assert posting.price(d, 5200, 99999)["price"] == 15600                      # above max: max
    assert posting.price({**d, "mode": "undercut"}, 5200, 4900)["price"] == 4899
    assert posting.price(d, 130, 110, vendor=120)["action"] == "hold"           # never at or under a vendor's price
    assert posting.price(d, 130, 110, craft=115)["action"] == "hold"            # nor under what it costs to craft


def test_api_and_data_file(tmp_path):
    from goldintel.api.server import App
    from goldintel.companion.datafile import build
    from goldintel.db.repository import SQLiteRepository
    db = str(tmp_path / "p.db")
    SQLiteRepository(db).close()
    app = App(db)
    got = app.dispatch("GET", "/api/posting-rules", {}, b"")
    assert got["rules"]["default"]["min"] == 70 and got["classes"]["7"] == "Trade goods"
    app.dispatch("POST", "/api/posting-rules", {}, json.dumps({"default": {"min": 80}, "items": {"2589": {"hold": True}}}).encode())
    with pytest.raises(Exception):
        app.dispatch("POST", "/api/posting-rules", {}, json.dumps({"default": {"mode": "x"}}).encode())
    out = build(app.services())
    assert out["post"]["d"]["min"] == 80 and out["post"]["i"] == {2589: {"hold": True}}


def test_sniper_settings_api_and_data_file(tmp_path):
    from goldintel.api.server import App
    from goldintel.companion.datafile import build
    from goldintel.db.repository import SQLiteRepository
    db = str(tmp_path / "s.db")
    SQLiteRepository(db).close()
    app = App(db)
    assert app.dispatch("GET", "/api/sniper-settings", {}, b"")["pct"] == 40
    assert "snipe" not in build(app.services())                   # untouched: the addon keeps its own
    app.dispatch("POST", "/api/sniper-settings", {}, json.dumps({"pct": 30, "roi": 25, "min_profit": 15000, "resale": False}).encode())
    with pytest.raises(Exception):
        app.dispatch("POST", "/api/sniper-settings", {}, json.dumps({"vendor": False, "flip": False, "resale": False}).encode())
    sn = build(app.services())["snipe"]
    assert sn["pct"] == 30 and sn["min_profit"] == 15000 and sn["resale"] is False and sn["t"] > 0


def test_usual_price_setting_median_by_default_resale_opt_in():
    import pytest as _pt
    from goldintel import posting as P
    r = P.validate({})
    assert r["default"]["usual"] == "median"                 # the user hasn't decided: the median stays
    assert P.usual_price(r["default"], 1500, 500, resale=450) == 1500
    r = P.validate({"default": {"usual": "resale"}, "items": {"2772": {"usual": "median"}}})
    assert P.usual_price(r["default"], 1500, 500, resale=450) == 450
    assert P.usual_price(r["default"], 1500, 500, resale=None) == 1500      # no quote: the median
    assert P.usual_price(r["default"], None, 500) == 500
    assert P.resolve(r, 2772, None)["usual"] == "median" and P.for_addon(r)["d"]["usual"] == "resale"
    with _pt.raises(ValueError):
        P.validate({"default": {"usual": "average"}})
