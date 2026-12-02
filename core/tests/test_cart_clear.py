"""Clear cart / Remove from cart in game (user request 2026-12-02), the app side and the round trip.

The game hides the app's lines by key (GoldIntelDB.cartGone) and its save names them; the importer removes
exactly those keys from the app's cart and tombstones them (cart.done -> the data file's cartDone), so a line
added in the app meanwhile (a key the game never saw) survives, and the next data file doesn't show the
cleared lines again. All ids and prices are SYNTHETIC."""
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

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def dbpath(tmp_path_factory):
    return make_db(str(tmp_path_factory.mktemp("cc") / "sample.db"))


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


def line(k, iid=2589, q=5):
    return {"k": k, "id": iid, "q": q, "max": 100, "from": "horde", "to": "", "group": "item", "why": ""}


def sv(gone: dict, extra: str = "") -> bytes:
    body = ", ".join(f'["{k}"] = {v}' for k, v in gone.items())
    return ('GoldIntelDB = { ["schema"] = 2, ["accountKey"] = "acc", ["savedAt"] = 1795600000, '
            f'["cartGone"] = {{ {body} }}{extra} }}').encode()


def keys(repo):
    return [c["k"] for c in repo.get_setting("cart") or []]


def test_import_removes_exactly_the_named_keys_and_tombstones_them(app):
    repo = app.services().repo
    call(app, "POST", "/api/cart", {"items": [line("cA"), line("cB"), line("cC")], "seen": []})
    rev0 = call(app, "GET", "/api/cart")["rev"]
    repo.set_setting("cart.check", {"cA": {"ok": 1}, "cC": {"ok": 1}})
    rep = I.import_export(repo, sv({"cA": 1795600000, "cB": 1795600000}))
    assert keys(repo) == ["cC"]
    assert rep.cart_removed == 2
    done = repo.get_setting(I.CART_DONE_SETTING)
    assert {"cA", "cB"} <= set(done)
    assert repo.get_setting("cart.check") == {"cC": {"ok": 1}}          # the removed lines' checks go too
    assert call(app, "GET", "/api/cart")["rev"] == rev0 + 1             # an open page learns its copy is older
    assert {"cA", "cB"} <= set(user_state(Services(repo), 1795600100000)["cartDone"])


def test_a_line_added_in_the_app_meanwhile_survives(app):
    repo = app.services().repo
    call(app, "POST", "/api/cart", {"items": [line("cA")], "seen": []})
    call(app, "POST", "/api/cart", {"items": [line("cLater", iid=2772)], "seen": []})   # after the game's data file
    I.import_export(repo, sv({"cA": 1795600000}))
    assert keys(repo) == ["cLater"]


def test_the_same_save_imported_again_changes_nothing(app):
    repo = app.services().repo
    call(app, "POST", "/api/cart", {"items": [line("cA"), line("cB")], "seen": []})
    I.import_export(repo, sv({"cA": 1795600000}))
    rev = call(app, "GET", "/api/cart")["rev"]
    done = dict(repo.get_setting(I.CART_DONE_SETTING))
    rep = I.import_export(repo, sv({"cA": 1795600000}))
    assert keys(repo) == ["cB"] and rep.cart_removed == 0
    assert call(app, "GET", "/api/cart")["rev"] == rev
    assert repo.get_setting(I.CART_DONE_SETTING) == done                 # first removal time kept


def test_an_in_game_addition_removed_in_the_same_save_is_not_added(app):
    repo = app.services().repo
    add = ', ["cartAdd"] = { { ["k"] = "g1", ["id"] = 2772, ["q"] = 2, ["max"] = 150, ["at"] = "horde" } }'
    I.import_export(repo, sv({"g1": 1795600000}, add))
    assert keys(repo) == []


def test_bad_cartgone_values_are_ignored(app):
    repo = app.services().repo
    call(app, "POST", "/api/cart", {"items": [line("cA")], "seen": []})
    I.import_export(repo, b'GoldIntelDB = { ["schema"] = 2, ["accountKey"] = "acc", ["savedAt"] = 1795600000, ["cartGone"] = "junk" }')
    assert keys(repo) == ["cA"]
    assert I._cart_gone_keys([True, "", "cA", 5]) == {"cA", "5"}


def _no_lua() -> bool:
    import luarun
    return luarun.find_lib() is None


def _run_addon(src_tail: str, data_lua: str, db_lua: str, name: str) -> None:
    import luarun
    L = luarun.Lua()
    src = (f"ADDON_DIR = {str(ROOT / 'addon' / 'GoldIntel')!r}; TEST_DIR = {str(ROOT / 'tools' / 'addon_test')!r}\n"
           + ("LUA51_EMULATE = true\n" if L.emulates51 else "")
           + 'dofile(TEST_DIR .. "/mock_wow.lua")\nif LUA51_EMULATE then dofile(TEST_DIR .. "/compat51.lua") end\n'
           + db_lua + "\n" + data_lua
           + '\nlocal ns = {}\nfor line in io.lines(ADDON_DIR .. "/GoldIntel.toc") do line = line:gsub("\\r", "")\n'
           + '  if line ~= "" and not line:match("^#") and line ~= "GoldIntelData.lua" then assert(loadfile(ADDON_DIR .. "/" .. line))("GoldIntel", ns) end end\n'
           + 'fire("ADDON_LOADED", "GoldIntel"); fire("PLAYER_LOGIN")\n'
           + 'local function cartKeys() local t = {}; for _, c in ipairs(ns.cartList()) do t[#t + 1] = c.k end; table.sort(t); return table.concat(t, ",") end\n'
           + src_tail)
    try:
        err = L.run(src.encode(), name)
    finally:
        L.close()
    assert err is None, err


@pytest.mark.skipif(_no_lua(), reason="no liblua (the Windows runner; ci.yml runs the addon on Linux)")
def test_round_trip_game_clear_to_app_and_back(app, tmp_path):
    """Game clear -> saved variables -> importer -> app cart empty for those keys (a line added in the app
    meanwhile survives) -> the app's next data file -> the game shows only the new line and forgets the keys."""
    from goldintel.companion.datafile import build, render
    repo = app.services().repo
    call(app, "POST", "/api/cart", {"items": [line("cA"), line("cB", iid=2772)], "seen": []})
    data1 = render(build(Services(repo), 1795600000 * 1000))
    svfile, out = tmp_path / "GoldIntel.lua", tmp_path / "o.txt"
    # 1. in game: the app's two lines plus one added here, then Clear cart (confirmed), then /reload writes the save
    _run_addon(
        'ns.cartAddLocal(4306, 2, 700)\n'
        f'local before = cartKeys()\nlocal n = ns.cartClear()\n'
        'fire("PLAYER_LOGOUT")\n'
        f'local f = assert(io.open({str(svfile)!r}, "w")); f:write(serializeSV("GoldIntelDB", GoldIntelDB)); f:close()\n'
        f'local o = assert(io.open({str(out)!r}, "w")); o:write(before .. "|" .. n .. "|" .. cartKeys()); o:close()\n',
        data1, 'GoldIntelDB = { accountKey = "acc" }', "clear1.lua")
    before, n, after = out.read_text().split("|")
    assert before.startswith("cA,cB,g") and n == "3" and after == ""
    # 2. meanwhile a line is added in the app (after the data file the game read)
    call(app, "POST", "/api/cart", {"items": [line("cNew", iid=2592)], "seen": []})
    # 3. the app imports the save
    I.import_export(repo, svfile.read_bytes())
    assert keys(repo) == ["cNew"]
    assert {"cA", "cB"} <= set(repo.get_setting(I.CART_DONE_SETTING))
    # 4. the next data file: only the new line, the cleared keys in cartDone; the game (same saved data) shows
    #    only cNew and forgets the keys the app confirmed
    data2 = render(build(Services(repo), 1795600200 * 1000))
    assert "cA" not in [c["k"] for c in user_state(Services(repo), 1795600200000).get("cart", [])]
    _run_addon(
        f'local o = assert(io.open({str(out)!r}, "w")); local g = 0; for _ in pairs(GoldIntelDB.cartGone or {{}}) do g = g + 1 end\n'
        'o:write(cartKeys() .. "|" .. g); o:close()\n',
        data2, svfile.read_text(), "clear2.lua")
    shown, gone_left = out.read_text().split("|")
    assert shown == "cNew"
    # the in-game addition's key is tombstoned too (cartDone), so nothing is left to remember
    assert gone_left == "0"
