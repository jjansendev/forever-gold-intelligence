"""Tab audit batch B: item variants (random-suffix gear) and cart-line identity, app side.
TAB-APPB-005/006/007/008/009/016, TAB-APPC-008, TAB-PAR-004/005 (importer). All ids and prices are SYNTHETIC."""
import json
from collections import Counter

from goldintel.api.server import App
from goldintel.companion import importer as I
from goldintel.companion.datafile import user_state
from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.markets import canonical_market
from goldintel.services import Services

NOW = 1_795_000_000_000
H = 3_600_000
HORDE, NEUTRAL, ALLIANCE = "forever.us.pvp.horde", "forever.us.pvp.neutral", "forever.us.pvp.alliance"
GEAR = 9_500_001


def scan(repo, market, at, rows):
    """rows: [(item_id, variant or None, unit, auction_ref)]"""
    obs = [{"item_id": i, "variant": v, "quantity": 1, "unit_buyout": u, "auction_ref": ref} for i, v, u, ref in rows]
    IngestService(repo, clock=lambda: at).import_bytes(
        "addon", json.dumps({"observed_at": at, "complete": True, "observations": obs}).encode(),
        parser="json", market_id=market, scope="all")
    repo.commit()


def make(tmp_path):
    path = str(tmp_path / "b.db")
    repo = SQLiteRepository(path)
    for f in ("horde", "neutral", "alliance"):
        repo.upsert_market(canonical_market("us", "pvp", f))
    scan(repo, HORDE, NOW - 2 * H, [(GEAR, "sfx:1017", 500, "a1"), (GEAR, "sfx:1050", 9000, "a2")])
    app = App(path, clock=lambda: NOW)
    return app, repo


def call(app, method, path, body=None, query=None):
    return app.dispatch(method, path, query or {}, json.dumps(body or {}).encode())


# ── cart lines keep their variant (TAB-APPB-008 / TAB-APPC-008) ─────────────────────────────────────
def test_variant_lines_are_stored_priced_and_exported_as_their_own_lines(tmp_path):
    app, repo = make(tmp_path)
    line = {"group": "flip", "id": GEAR, "q": 1, "max": 20000, "from": "horde", "to": "horde", "sell": 0}
    r = call(app, "POST", "/api/cart", {"items": [dict(line, k="m", var="sfx:1017"), dict(line, k="e", var="sfx:1050"),
                                                  dict(line, k="p")], "market": HORDE, "seen": []})
    by = {c["k"]: c for c in r["items"]}
    assert r["saved"] == 3 and not r["dropped"]
    assert by["m"]["var"] == "sfx:1017" and by["e"]["var"] == "sfx:1050" and "var" not in by["p"]
    # each variant is priced as itself, not as the plain item (which has no listing)
    assert by["m"]["price"] == 500 and by["e"]["price"] == 9000 and by["p"].get("price") is None
    rows = {c["k"]: c for c in user_state(Services(repo, clock=lambda: NOW), NOW)["cart"]}
    assert rows["m"]["v"] == "sfx:1017" and rows["m"]["sx"] == 1017 and rows["e"]["sx"] == 1050
    assert "v" not in rows["p"] and "sx" not in rows["p"]


def test_a_variant_that_is_not_a_variant_key_is_refused_with_a_reason(tmp_path):
    app, _ = make(tmp_path)
    r = call(app, "POST", "/api/cart", {"items": [{"k": "x", "group": "item", "id": GEAR, "q": 1, "max": 10, "from": "horde",
                                                   "to": "", "var": "<script>"}], "seen": []})
    assert r["saved"] == 0 and r["dropped"][0]["k"] == "x" and "variant" in r["dropped"][0]["why"]


def test_old_cart_lines_without_a_variant_still_load_save_and_export(tmp_path):
    app, repo = make(tmp_path)
    repo.set_setting("cart", [{"k": "old", "id": GEAR, "q": 2, "max": 600, "from": "horde", "to": "", "sell": 0,
                               "group": "item", "why": ""}])
    repo.commit()
    view = call(app, "GET", "/api/cart")
    assert [c["k"] for c in view["items"]] == ["old"]
    r = call(app, "POST", "/api/cart", {"items": [dict(view["items"][0], q=3)], "seen": ["old"], "edited": ["old"]})
    assert r["saved"] == 1 and repo.get_setting("cart")[0]["q"] == 3
    assert user_state(Services(repo, clock=lambda: NOW), NOW)["cart"][0]["id"] == GEAR


# ── Neutral ⇄ Faction "Plan from: My cart" (TAB-APPB-005), limit (006) and profit (007) ────────────────
def opp(key, direction="neutral -> horde"):
    return {"item_key": key, "name": "Thing", "direction": direction, "units": 3, "cost": 300, "profit": 300,
            "profit_per_unit": 100, "roi": 1.0, "sell_market": HORDE, "sell_unit": 250, "buy_below": 150,
            "tiers": [[100, 2], [120, 1], [140, 5]], "explanation": [], "assumptions": [], "sell_demand": None,
            "max_buy": 120, "cut_rate": 0.05}


PAIRS = [{"faction_market": HORDE, "neutral_market": NEUTRAL, "faction": "horde"}]


def finish(svc, opps):
    return svc._cross_finish(PAIRS, opps, Counter(), 1, 0.15, 100_000, 1.0, {"from_cart": True})


def test_plan_from_cart_matches_variant_lines_old_lines_and_ignores_the_other_pair(tmp_path):
    _, repo = make(tmp_path)
    svc = Services(repo, clock=lambda: NOW)
    cart = {"k": "c1", "group": "cross", "id": 9974, "name": "Thing", "q": 3, "max": 130, "from": "neutral", "to": "horde"}
    # a line added from the variant row (var kept): planned
    repo.set_setting("cart", [dict(cart, var="bz:12760;")])
    out = finish(svc, [opp("9974|bz:12760;"), opp("9974|bz:99;")])
    assert out["plan_cart"] == {"items": 1, "used": 1, "missing": []}
    assert [r["item_key"] for r in out["plan"]["rows"]] == ["9974|bz:12760;"]
    # a line saved before lines kept their variant (no var), only variant rows today: still planned
    repo.set_setting("cart", [cart])
    out = finish(svc, [opp("9974|bz:12760;")])
    assert out["plan_cart"]["used"] == 1 and out["plan_cart"]["missing"] == []
    # a line for the Alliance pair, seen on the Horde page: left out quietly, not "no longer profitable"
    repo.set_setting("cart", [dict(cart, to="alliance", name="For Alliance")])
    out = finish(svc, [opp("9974")])
    assert out["plan_cart"] == {"items": 0, "used": 0, "missing": []}


def test_cross_rows_carry_the_planned_limit_and_the_adjusted_profit(tmp_path):
    _, repo = make(tmp_path)
    svc = Services(repo, clock=lambda: NOW)
    out = svc._cross_finish(PAIRS, [opp("9974")], Counter(), 1, 0.15, 0, 1.0, {})
    o = out["opportunities"][0]
    assert "tiers" not in o and o["buy_top"] == 120            # the dearest listing of the row's 3 units
    assert o["profit_per_unit"] == o["profit"] // o["units"]   # after sell-through and deposits, like Profit


# ── My Auctions compares gear with its own variant (TAB-APPB-009) ──────────────────────────────────
def own(repo, auction_id, unit):
    repo.conn.execute("INSERT OR IGNORE INTO character (character_id, name, realm, region, faction) VALUES (1,'Me','r','us','horde')")
    repo.conn.execute("INSERT INTO own_auction (character_id, house, market_id, auction_id, item_id, quantity, buyout, status, "
                      "time_left_s, seen_at, unit_price) VALUES (1,'f',?,?,?,1,?,0,43200,?,?)",
                      (HORDE, auction_id, GEAR, unit, NOW - H, unit))
    repo.commit()


def test_my_auctions_compares_a_variant_auction_with_its_own_variant(tmp_path):
    _, repo = make(tmp_path)
    # my "of the Eagle" at 9500 (listed in the scan at that price under sfx:1050), someone else's at 9000
    scan(repo, HORDE, NOW - H, [(GEAR, "sfx:1017", 500, "b1"), (GEAR, "sfx:1050", 9000, "b2"),
                                (GEAR, "sfx:1050", 9500, "b3")])
    own(repo, 77, 9500)
    a = Services(repo, clock=lambda: NOW).my_auctions()["auctions"][0]
    assert a["item_key"] == f"{GEAR}|sfx:1050" and a["compared"] is True
    assert a["cheapest"] == 9000 and a["undercut"] is True       # not compared with the 5s "of the Monkey"


def test_my_auctions_says_not_compared_when_the_variant_cant_be_told(tmp_path):
    _, repo = make(tmp_path)
    own(repo, 78, 123456)                                         # matches no listing's price; no plain listing
    a = Services(repo, clock=lambda: NOW).my_auctions()["auctions"][0]
    assert a["compared"] is False and a["cheapest"] is None and a["undercut"] is False and a["variant_note"]


# ── Item page "At every house" sells at the lower of the median and the current lowest (TAB-APPB-016) ──
def test_item_page_flip_sells_at_the_lower_of_median_and_current_lowest(tmp_path):
    _, repo = make(tmp_path)
    for d in range(8, 0, -1):          # a 30-day median of about 1000 at Neutral, then a current lowest of 800
        scan(repo, NEUTRAL, NOW - d * 24 * H, [(9_500_002, None, 1000, f"n{d}a"), (9_500_002, None, 1000, f"n{d}b")])
        scan(repo, HORDE, NOW - d * 24 * H, [(9_500_002, None, 400, f"h{d}a")])
    scan(repo, NEUTRAL, NOW - H, [(9_500_002, None, 800, "nnow")])
    scan(repo, HORDE, NOW - H, [(9_500_002, None, 400, "hnow")])
    svc = Services(repo, clock=lambda: NOW)
    svc.refresh_rollups(NOW - 10 * 24 * H)
    rows = {r["market_id"]: r for r in svc.item_houses(HORDE, "9500002")}
    n = rows[NEUTRAL]
    assert n["median_30d"] and n["median_30d"] > 800 and n["current_min"] == 800
    assert n["flip_profit"] == round(800 * (1 - n["cut_rate"]) - 400)


# ── In-game edits of a line the app already has (TAB-PAR-004/005) ──────────────────────────────────
def sv(entries: str) -> bytes:
    return (b'GoldIntelDB = { ["schema"] = 2, ["accountKey"] = "acc", ["savedAt"] = 1795600000, ["cartAdd"] = { '
            + entries.encode() + b' } }')


def test_an_in_game_edit_of_an_app_line_changes_that_line(tmp_path):
    _, repo = make(tmp_path)
    repo.set_setting("cart", [{"k": "cA", "id": 2589, "q": 10, "max": 100, "from": "horde", "to": "", "sell": 0,
                               "group": "flip", "why": ""}])
    repo.commit()
    I.import_export(repo, sv('{ ["k"] = "cA", ["id"] = 2589, ["q"] = 5, ["max"] = 120, ["at"] = "horde", ["e"] = true, ["t"] = 1795600000 }'))
    cart = repo.get_setting("cart")
    assert [(c["k"], c["q"], c["max"], c["group"]) for c in cart] == [("cA", 5, 120, "flip")]
    # the same save imported again doesn't undo an edit made in the app since
    cart[0]["q"] = 7
    repo.set_setting("cart", cart)
    I.import_export(repo, sv('{ ["k"] = "cA", ["id"] = 2589, ["q"] = 5, ["max"] = 120, ["at"] = "horde", ["e"] = true, ["t"] = 1795600000 }'))
    assert repo.get_setting("cart")[0]["q"] == 7
