"""Cart: price age, expected profit and Re-check prices. All ids and prices are SYNTHETIC."""
import json

from goldintel.api.server import App
from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.markets import canonical_market

NOW = 1_795_000_000_000
H = 3_600_000
HORDE, NEUTRAL = "forever.us.pvp.horde", "forever.us.pvp.neutral"
CLOTH, ORE = 9_400_001, 9_400_002


def scan(repo, market, at, prices):
    obs = [{"item_id": i, "quantity": 20, "unit_buyout": p, "auction_ref": f"{market}{i}{at}"} for i, p in prices.items()]
    IngestService(repo, clock=lambda: at).import_bytes(
        "addon", json.dumps({"observed_at": at, "complete": True, "observations": obs}).encode(),
        parser="json", market_id=market, scope="all")
    repo.commit()


def make(tmp_path):
    path = str(tmp_path / "cart.db")
    repo = SQLiteRepository(path)
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    repo.upsert_market(canonical_market("us", "pvp", "neutral"))
    scan(repo, HORDE, NOW - 2 * H, {CLOTH: 100, ORE: 1000})
    scan(repo, NEUTRAL, NOW - 2 * H, {CLOTH: 300})
    clock = {"t": NOW}
    app = App(path, clock=lambda: clock["t"])
    return app, repo, clock


def call(app, method, path, body=None, query=None):
    return app.dispatch(method, path, query or {}, json.dumps(body or {}).encode())


def test_saved_lines_get_price_age_and_profit(tmp_path):
    app, repo, _ = make(tmp_path)
    items = [{"k": "a", "group": "cross", "id": CLOTH, "q": 10, "max": 110, "from": "horde", "to": "neutral", "sell": 300},
             {"k": "b", "group": "shuffle", "id": ORE, "q": 4, "max": 1050, "from": "horde", "to": "", "profit": 250,
              "price": 990, "seen": NOW - 5 * H},
             {"k": "c", "group": "craft", "id": 2, "q": 1, "max": 50, "from": "vendor", "to": ""}]
    r = call(app, "POST", "/api/cart", {"items": items, "market": HORDE})
    by = {i["k"]: i for i in r["items"]}
    # no price given: the latest horde value and its time are stored
    assert by["a"]["price"] == 100 and by["a"]["seen"] == NOW - 2 * H and by["a"]["added"] == NOW
    assert by["a"]["market"] == HORDE
    assert by["a"]["profit_unit"] == round(300 * 0.85 - 100) and by["a"]["profit_basis"].startswith("estimate")
    # the page's own numbers win
    assert by["b"]["price"] == 990 and by["b"]["seen"] == NOW - 5 * H and by["b"]["profit_unit"] == 250
    assert by["c"].get("price") is None and by["c"]["profit_unit"] is None     # vendor reminder, no sale
    # saving again keeps when each line was added and the price it was planned on
    r2 = call(app, "POST", "/api/cart", {"items": [{**i, "q": 12} for i in r["items"]], "market": HORDE})
    assert {i["k"]: i["added"] for i in r2["items"]}["a"] == NOW and r2["items"][0]["price"] == 100


def test_recheck_flags_moved_stale_and_over_limit(tmp_path):
    app, repo, clock = make(tmp_path)
    items = [{"k": "a", "group": "cross", "id": CLOTH, "q": 10, "max": 110, "from": "horde", "to": "neutral", "sell": 300},
             {"k": "b", "group": "flip", "id": ORE, "q": 4, "max": 1200, "from": "horde", "to": "horde", "sell": 1500},
             {"k": "n", "group": "flip", "id": 9_400_009, "q": 1, "max": 5, "from": "horde", "to": "horde"},
             {"k": "v", "group": "craft", "id": 2, "q": 1, "max": 50, "from": "vendor", "to": ""}]
    call(app, "POST", "/api/cart", {"items": items, "market": HORDE})
    # an hour later cloth is 30% dearer (over the 110 limit); ore barely moved
    clock["t"] = NOW + H
    scan(repo, HORDE, NOW + H - 60_000, {CLOTH: 130, ORE: 1020})
    r = call(app, "POST", "/api/cart/recheck", {"market": HORDE})
    by = {i["k"]: i["check"] for i in r["items"]}
    assert set(by["a"]["flags"]) == {"moved_up", "over_limit"} and by["a"]["now"] == 130
    assert abs(by["a"]["change"] - 0.3) < 1e-9 and by["a"]["profit_now"] == round(300 * 0.85 - 100) - 30
    assert by["b"]["flags"] == [] and by["b"]["seen"] == NOW + H - 60_000
    assert by["n"]["flags"] == ["no_data"]                    # never seen: says so, no made-up price
    assert by["v"]["flags"] == ["vendor"]
    assert r["recheck"]["flagged"] == 2
    # GET /api/cart shows the last check; 12 h later with no new scan everything is stale
    assert call(app, "GET", "/api/cart")["items"][0]["check"]["now"] == 130
    clock["t"] = NOW + 13 * H
    r = call(app, "POST", "/api/cart/recheck", {"market": HORDE, "threshold": 0.5})
    by = {i["k"]: i["check"] for i in r["items"]}
    assert "stale" in by["b"]["flags"] and by["b"]["age_h"] >= 11.9
    assert "moved_up" not in by["a"]["flags"] and "over_limit" in by["a"]["flags"]   # 30% < 50% threshold


def test_recheck_validates_input(tmp_path):
    app, _, _ = make(tmp_path)
    import pytest
    from goldintel.api.server import ApiError
    with pytest.raises(ApiError) as e:
        call(app, "POST", "/api/cart/recheck", {"threshold": -1})
    assert e.value.status == 400


def test_adding_a_line_again_prices_it_again(tmp_path):
    app, repo, clock = make(tmp_path)
    line = {"k": "a", "group": "flip", "id": CLOTH, "q": 1, "max": 200, "from": "horde", "to": "horde", "sell": 300, "added": 1}
    call(app, "POST", "/api/cart", {"items": [line], "market": HORDE})
    clock["t"] = NOW + H
    scan(repo, HORDE, NOW + H - 60_000, {CLOTH: 150})
    same = call(app, "POST", "/api/cart", {"items": [line], "market": HORDE})["items"][0]
    assert same["price"] == 100                                  # an edit keeps the price it was planned on
    again = call(app, "POST", "/api/cart", {"items": [{**line, "added": 2}], "market": HORDE})["items"][0]
    assert again["price"] == 150 and again["seen"] == NOW + H - 60_000


def test_recheck_compares_like_with_like_for_a_line_priced_from_the_quote(monkeypatch):
    """GB-167 (GAP-001): a line saved while its item isn't live is priced at the trust model's buy price
    (max(median, last seen)). Re-check compared that with the raw last price: with no new data the line
    was flagged moved_down and its profit_now inflated. Same data, same instant: no move."""
    import types
    from goldintel import cartcheck
    from goldintel.market import quote as quote_mod
    obs = NOW - 20 * H

    class PV:            # history.PriceView of an item that isn't live
        value, is_live, last_value, observed_at, source = None, False, 8_000, obs, "blizzard"

    class Q:             # TrustModel.buy_price: max(median 10_000, last 8_000)
        value, basis, confidence, observed_at, age_s, flags = 10_000, "median", 0.4, obs, 72_000, ("stale",)

        def to_dict(self):
            return {"value": self.value}

    class TM:
        def __init__(self, *a, **k):
            pass

        def buy_price(self, item):
            return Q()
    monkeypatch.setattr(quote_mod, "TrustModel", TM)
    mk = types.SimpleNamespace(faction="horde")
    svc = types.SimpleNamespace(h=types.SimpleNamespace(live_price=lambda m, i, n: PV()),
                                repo=types.SimpleNamespace(get_market=lambda m: mk), house_pairs=lambda m: [])
    items = [{"k": "a1", "id": 2772, "from": "horde", "to": "neutral", "group": "cross", "q": 5, "max": 20_000, "sell": 15_000}]
    cartcheck.fill_prices(svc, items, {}, "m1", NOW)
    assert items[0]["price"] == 10_000 and items[0]["basis"] == "median"
    r = cartcheck.recheck(svc, items, market_hint="m1", now=NOW)["a1"]
    assert r.get("change") == 0 and "moved_down" not in r["flags"] and "moved_up" not in r["flags"]
    prof, _ = cartcheck.profit_of(items[0])
    assert r["profit_now"] == prof                     # nothing moved: the planned profit
    assert r["flags"] == ["stale"]                    # still says the data isn't current
    # a line the page priced itself (an observed listing price) is still compared with the raw prices
    own = [{"k": "b1", "id": 2772, "from": "horde", "to": "neutral", "group": "cross", "q": 5, "max": 20_000,
            "sell": 15_000, "price": 8_000, "seen": obs}]
    r2 = cartcheck.recheck(svc, own, market_hint="m1", now=NOW)["b1"]
    assert r2["change"] == 0
