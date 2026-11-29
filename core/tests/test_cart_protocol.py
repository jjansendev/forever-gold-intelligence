"""Cart save protocol (decision 2: seen keys + base_rev) and the cart's game <-> app sync.
GB-004 (APP-003 + INT-001), GB-036 (APP-001), GB-025 (INT-002), GB-026 (EDGE-009), GB-006 (INT-003, app side).
All ids and prices are SYNTHETIC."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from make_sample_db import build as make_db  # noqa: E402

from goldintel.api.server import App  # noqa: E402
from goldintel.companion import importer as I  # noqa: E402
from goldintel.companion.datafile import user_state  # noqa: E402
from goldintel.services import Services  # noqa: E402


@pytest.fixture(scope="module")
def dbpath(tmp_path_factory):
    return make_db(str(tmp_path_factory.mktemp("cp") / "sample.db"))


@pytest.fixture
def app(dbpath):
    a = App(dbpath)
    repo = a.services().repo
    for k in ("cart", I.CART_DONE_SETTING, "cart.rev", "cart.bought", "cart.check", "sv_receipt"):
        repo.set_setting(k, None)
    repo.commit()
    return a


def call(app, m, p, b=None):
    return app.dispatch(m, p, {}, json.dumps(b or {}).encode())


def sv_add(k, q=20, mx=150, iid=2772, extra=""):
    return (b'GoldIntelDB = { ["schema"] = 2, ["accountKey"] = "acc", ["savedAt"] = 1795600000, ["cartAdd"] = { { ["k"] = "'
            + k.encode() + b'", ["id"] = ' + str(iid).encode() + b', ["q"] = ' + str(q).encode() + b', ["max"] = '
            + str(mx).encode() + b', ["at"] = "horde", ["to"] = "", ["g"] = "item"' + extra.encode() + b' } } }')


LINE = {"k": "cweb1", "id": 2589, "q": 5, "max": 100, "from": "horde", "to": "", "group": "item", "why": ""}


def page_save(app, view, items, edited=None, **kw):
    """What app.js Cart.save posts: the lines, the keys it loaded (seen) and the revision they're from."""
    body = {"items": items, "seen": [c["k"] for c in view["items"]], "base_rev": view["rev"], **kw}
    if edited is not None:
        body["edited"] = edited
    return call(app, "POST", "/api/cart", body)


def test_line_added_in_game_after_the_page_loaded_survives_the_pages_save(app):
    """INT-001 (cart_race.py): the page posts its stale list; the in-game line must not be tombstoned."""
    repo = app.services().repo
    call(app, "POST", "/api/cart", {"items": [LINE], "seen": []})
    view = call(app, "GET", "/api/cart")                        # what the open page holds
    I.import_export(repo, sv_add("g1795600000772"))
    assert [c["k"] for c in repo.get_setting("cart")] == ["cweb1", "g1795600000772"]
    mine = [dict(view["items"][0], q=6)]
    r = page_save(app, view, mine, edited=["cweb1"])
    keys = [c["k"] for c in repo.get_setting("cart")]
    assert keys == ["cweb1", "g1795600000772"]
    assert not (repo.get_setting(I.CART_DONE_SETTING) or {})
    assert "cartDone" not in user_state(Services(repo), 1795600100000)
    assert r["stale"] is True and {c["k"] for c in r["items"]} == set(keys)   # the page takes the app's list
    assert next(c for c in repo.get_setting("cart") if c["k"] == "cweb1")["q"] == 6


def test_failed_cart_load_then_add_does_not_wipe_the_saved_cart(app):
    """APP-003 (app003_cart_wipe.js): the load failed, so the page holds nothing and has seen nothing;
    its next "+ Cart" posts one new line. The saved lines stay; nothing is tombstoned."""
    repo = app.services().repo
    two = [dict(LINE, k="c1", id=2589, name="Linen Cloth"), dict(LINE, k="c2", id=2592, name="Wool Cloth")]
    call(app, "POST", "/api/cart", {"items": two, "seen": []})
    r = call(app, "POST", "/api/cart", {"items": [dict(LINE, k="c3", id=2770, name="Copper Ore")], "seen": [], "base_rev": 0})
    assert [c["k"] for c in repo.get_setting("cart")] == ["c1", "c2", "c3"]
    assert not repo.get_setting(I.CART_DONE_SETTING)
    assert r["saved"] == 1 and r["stale"] is True


def test_old_client_without_seen_merges_and_deletes_only_what_it_names(app):
    """Decision 2: no seen -> merge semantics; deletions only through remove."""
    repo = app.services().repo
    call(app, "POST", "/api/cart", {"items": [dict(LINE, k="a"), dict(LINE, k="b", id=2592)], "seen": []})
    call(app, "POST", "/api/cart", {"items": [dict(LINE, k="a", q=9)]})
    cart = {c["k"]: c for c in repo.get_setting("cart")}
    assert set(cart) == {"a", "b"} and cart["a"]["q"] == 9
    call(app, "POST", "/api/cart", {"items": [], "remove": ["b"]})
    assert [c["k"] for c in repo.get_setting("cart")] == ["a"]
    assert "b" in repo.get_setting(I.CART_DONE_SETTING)


def test_seen_line_left_out_is_deleted_and_tombstoned(app):
    """GI-068 still holds: a line the page saw and removed is deleted and the game is told."""
    repo = app.services().repo
    I.import_export(repo, sv_add("g1"))
    view = call(app, "GET", "/api/cart")
    page_save(app, view, [])
    assert repo.get_setting("cart") == []
    assert "g1" in repo.get_setting(I.CART_DONE_SETTING)
    I.import_export(repo, sv_add("g1"))                     # the game still has it: not brought back
    assert repo.get_setting("cart") == []


def test_line_removed_elsewhere_is_not_brought_back_by_a_page_that_still_holds_it(app):
    repo = app.services().repo
    call(app, "POST", "/api/cart", {"items": [dict(LINE, k="a"), dict(LINE, k="b", id=2592)], "seen": []})
    page1 = call(app, "GET", "/api/cart")
    page2 = call(app, "GET", "/api/cart")
    page_save(app, page2, [page2["items"][0]])              # another browser removes b
    r = page_save(app, page1, [dict(page1["items"][0], q=7), page1["items"][1]], edited=["a"])
    assert [c["k"] for c in repo.get_setting("cart")] == ["a"]
    assert [d["k"] for d in r["dropped"]] == ["b"] and "removed meanwhile" in r["dropped"][0]["why"]


def test_variant_key_line_is_reported_not_dropped_silently(app):
    """APP-001 (app001_cart_variant.sh): id NaN reaches the server as null; the save reports it."""
    r = call(app, "POST", "/api/cart", {"items": [dict(LINE, k="v1", id=None, name="Gear of the Bear")], "seen": []})
    assert r["saved"] == 0 and r["dropped"] and r["dropped"][0]["k"] == "v1" and r["dropped"][0]["name"] == "Gear of the Bear"
    r = call(app, "POST", "/api/cart", {"items": [dict(LINE, k="v2", id="9974|bz:12760;")], "seen": []})
    assert r["saved"] == 0 and r["dropped"][0]["k"] == "v2"


def test_full_cart_refusal_is_reported(app):
    repo = app.services().repo
    full = [dict(LINE, k=f"c{i}") for i in range(100)]
    call(app, "POST", "/api/cart", {"items": full, "seen": []})
    r = call(app, "POST", "/api/cart", {"items": [dict(LINE, k="extra")], "seen": []})
    assert r["saved"] == 0 and "full" in r["dropped"][0]["why"]
    assert len(repo.get_setting("cart")) == 100


def test_game_quantity_change_reaches_the_app_and_an_open_page_does_not_undo_it(app):
    """INT-002 (scenarios.py): an in-game line raised from q=5 to q=40 in game: the app takes 40."""
    repo = app.services().repo
    I.import_export(repo, sv_add("g1795600000123", q=5))
    view = call(app, "GET", "/api/cart")                    # a page opened now holds q=5
    I.import_export(repo, sv_add("g1795600000123", q=40))
    assert [(c["k"], c["q"]) for c in repo.get_setting("cart")] == [("g1795600000123", 40)]
    # the page edits another line: its unedited copy of the game line (q=5) doesn't overwrite 40
    page_save(app, view, view["items"] + [dict(LINE, k="cnew")], edited=["cnew"])
    assert {c["k"]: c["q"] for c in repo.get_setting("cart")} == {"g1795600000123": 40, "cnew": 5}
    # an edit in the app wins over the game's unchanged older copy at the next import
    view = call(app, "GET", "/api/cart")
    g = next(c for c in view["items"] if c["k"] == "g1795600000123")
    page_save(app, view, [dict(g, q=12), next(c for c in view["items"] if c["k"] == "cnew")], edited=["g1795600000123"])
    I.import_export(repo, sv_add("g1795600000123", q=40))   # the game hasn't changed it since
    assert {c["k"]: c["q"] for c in repo.get_setting("cart")}["g1795600000123"] == 12
    I.import_export(repo, sv_add("g1795600000123", q=50))   # the game changes it again: taken
    assert {c["k"]: c["q"] for c in repo.get_setting("cart")}["g1795600000123"] == 50


def test_cart_full_refusal_goes_into_the_receipt_the_game_shows(app):
    """EDGE-009 (e12): the game said 'Added ... to your cart'; the receipt now says it was refused."""
    repo = app.services().repo
    call(app, "POST", "/api/cart", {"items": [dict(LINE, k=f"c{i}") for i in range(100)], "seen": []})
    I.import_export(repo, sv_add("g2000"))
    rc = user_state(Services(repo), 1795600100000)["receipt"]["acc"]
    assert rc["cart"] == 1 and "cart full" in rc["msg"] and "not added" in rc["msg"]


def test_bought_count_goes_back_to_the_game_with_each_cart_line(app):
    """INT-003 app side (t_cartbought.lua): the data file carries the bought count per line."""
    repo = app.services().repo
    call(app, "POST", "/api/cart", {"items": [dict(LINE, k="cA", q=20)], "seen": []})
    I.import_export(repo, b'GoldIntelDB = { ["schema"] = 2, ["accountKey"] = "acc", ["savedAt"] = 1795600000, '
                          b'["cartBought"] = { ["cA"] = 15 } }')
    row = user_state(Services(repo), 1795600100000)["cart"][0]
    assert row["k"] == "cA" and row["bought"] == 15


def test_rev_is_returned_and_bumped_by_changes(app):
    repo = app.services().repo
    v0 = call(app, "GET", "/api/cart")["rev"]
    r = call(app, "POST", "/api/cart", {"items": [LINE], "seen": [], "base_rev": v0})
    assert r["rev"] == v0 + 1 and r["stale"] is False
    r2 = call(app, "POST", "/api/cart", {"items": r["items"], "seen": ["cweb1"], "base_rev": r["rev"]})
    assert r2["rev"] == r["rev"]                             # nothing changed: same revision
    I.import_export(repo, sv_add("g9"))
    assert call(app, "GET", "/api/cart")["rev"] == r["rev"] + 1


def test_shopping_list_page_reads_the_saved_list(app):
    """GB-018 (APP-006): the page loaded its list from localStorage only and saved it on open; the app's
    saved list (what the game shows) is now served for the page to load."""
    call(app, "POST", "/api/shopping-list/save", {"items": [{"rid": 9100002, "n": 3}], "craft": False})
    r = app.dispatch("GET", "/api/shopping-saved", {}, b"")
    assert r == {"items": [{"rid": 9100002, "n": 3}], "craft": False}
    assert call(app, "POST", "/api/shopping-list/save", {"items": "garbage"})["saved"] == 0


def _no_lua() -> bool:
    import luarun
    return luarun.find_lib() is None


@pytest.mark.skipif(_no_lua(), reason="no liblua (the Windows runner; ci.yml runs the addon on Linux)")
def test_cart_refusal_and_bought_reach_the_real_addon(app, tmp_path):
    """Round trip: Python data file (cart row with bought, receipt with the cart-full note) -> real Lua addon."""
    import luarun
    from goldintel.companion.datafile import build, render
    repo = app.services().repo
    call(app, "POST", "/api/cart", {"items": [dict(LINE, k=f"c{i}") for i in range(100)], "seen": []})
    I.import_export(repo, sv_add("g2000"))
    repo.set_setting("cart.bought", {"c0": 3})
    repo.commit()
    data = build(Services(repo), 1795600000 * 1000)
    out = tmp_path / "o.txt"
    root = Path(__file__).resolve().parents[2]
    L = luarun.Lua()
    src = (f"ADDON_DIR = {str(root / 'addon' / 'GoldIntel')!r}; TEST_DIR = {str(root / 'tools' / 'addon_test')!r}\n"
           + ("LUA51_EMULATE = true\n" if L.emulates51 else "")
           + 'dofile(TEST_DIR .. "/mock_wow.lua")\nif LUA51_EMULATE then dofile(TEST_DIR .. "/compat51.lua") end\n'
           + 'GoldIntelDB = { accountKey = "acc", cartBought = {} }\n' + render(data)      # counters wiped (t_cartbought.lua)
           + 'local ns = {}\nfor line in io.lines(ADDON_DIR .. "/GoldIntel.toc") do line = line:gsub("\\r", "")\n'
           + '  if line ~= "" and not line:match("^#") and line ~= "GoldIntelData.lua" then assert(loadfile(ADDON_DIR .. "/" .. line))("GoldIntel", ns) end end\n'
           + 'fire("ADDON_LOADED", "GoldIntel"); fire("PLAYER_LOGIN")\n'      # this session lost its own counter
           + f'local f = assert(io.open({str(out)!r}, "w")); f:write(tostring(ns.receiptText()) .. "|" .. tostring(ns.cartLeft(GoldIntelData.cart[1]))); f:close()\n')
    try:
        err = L.run(src.encode(), "cartrt.lua")
    finally:
        L.close()
    assert err is None, err
    text, left = out.read_text().rsplit("|", 1)
    assert "cart full" in text and left == "2"            # 5 planned, 3 bought (from the app's count): 2 left
