"""The cart from the dashboard to the game, end to end (2026-11-29: "data does not seem to be sent to the
cart", and "when I input the capital the quantities must change in game").

POST /api/cart send=true -> cartsync -> DataFileWorker (full build, then the quick write) -> GoldIntelData.lua.
The file written here is tools/addon_test/fixtures/cart_houses_data.lua, which test_cart_houses.lua loads
in the mock client (GI_REGEN_FIXTURE=1 rewrites it). Fit to my capital at Send to game: the split's
quantities go to the game (q; the line's own in q0), a send with it off restores them; Apply to cart
stores them in the cart (q0 kept for Restore full quantities). All ids and prices are SYNTHETIC."""
import json
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import luarun  # noqa: E402
from make_sample_db import build as make_db  # noqa: E402

from goldintel.api.server import App  # noqa: E402
from goldintel.cartalloc import FIT_SEND_SETTING, allocate, apply_snapshot  # noqa: E402
from goldintel.companion import datafile  # noqa: E402
from goldintel.markets import canonical_market  # noqa: E402

FIXTURE = ROOT / "tools" / "addon_test" / "fixtures" / "cart_houses_data.lua"
LINES = [
    {"k": "cA1", "id": 2589, "q": 20, "max": 120, "from": "alliance", "to": "neutral", "group": "cross", "name": "Linen", "sell": 300},
    {"k": "cA2", "id": 2592, "q": 10, "max": 400, "from": "alliance", "to": "neutral", "group": "cross", "name": "Wool", "sell": 900},
    {"k": "cN1", "id": 2772, "q": 5, "max": 300, "from": "neutral", "to": "horde", "group": "cross", "name": "Iron", "sell": 600},
    {"k": "cH1", "id": 2771, "q": 7, "max": 200, "from": "horde", "to": "", "group": "flip", "name": "Tin", "sell": 400},
    {"k": "cV1", "id": 2320, "q": 3, "max": 10, "from": "vendor", "to": "", "group": "craft", "name": "Thread"},
]


@pytest.fixture(scope="module")
def dbpath(tmp_path_factory):
    return make_db(str(tmp_path_factory.mktemp("cg") / "sample.db"))


@pytest.fixture
def env(dbpath, tmp_path):
    App.datafile_worker = None
    a = App(dbpath)
    repo = a.services().repo
    repo.upsert_market(canonical_market("us", "pvp", "alliance"))
    for k in ("cart", "cart.done", "cart.rev", "cart.bought", "cart.check", FIT_SEND_SETTING, "capital", "reserve"):
        repo.set_setting(k, None)
    repo.commit()
    sv = tmp_path / "_f_" / "WTF" / "Account" / "A" / "SavedVariables" / "GoldIntel.lua"
    sv.parent.mkdir(parents=True)
    addon = tmp_path / "_f_" / "Interface" / "AddOns" / "GoldIntel"
    addon.mkdir(parents=True)
    w = datafile.DataFileWorker(dbpath, lambda: str(sv), min_gap_s=0)
    assert w.run_once(force=True)["state"] == "ok"
    yield a, w, addon / datafile.FILE
    datafile.cache_path(dbpath).unlink(missing_ok=True)


def call(app, m, p, b=None):
    return app.dispatch(m, p, {}, json.dumps(b or {}).encode())


def send(app, w, body):
    r = call(app, "POST", "/api/cart", {"send": True, **body})
    st = w.quick_once()                     # what write_soon runs in the background
    assert st["state"] == "ok" and st["where"] == "quick", st
    return r


def cart_of(path: Path) -> str:
    m = re.search(r"\ncart=(\{.*?\}\}),\n", path.read_text(encoding="utf-8"))
    assert m, "no cart in the file"
    return m.group(1)


def run_lua(text: str, check: str):
    if not luarun.find_lib():
        pytest.skip("no Lua library")
    return luarun.Lua().run((text + "\n" + check).encode(), "cart")


def test_send_to_game_writes_every_line_with_its_house(env):
    app, w, out = env
    r = send(app, w, {"items": LINES, "seen": []})
    assert r["saved"] == 5 and r["dropped"] == [] and r["sending"] is False     # no worker on App in tests
    cart = cart_of(out)
    for ln in LINES:
        assert f'k="{ln["k"]}"' in cart and f'at="{ln["from"]}"' in cart
    text = out.read_text(encoding="utf-8")
    assert re.search(r"\ncartRev=\d+,", text), "the cart revision is in the file"
    assert run_lua(text, "assert(#GoldIntelData.cart == 5 and GoldIntelData.cart[1].at == 'alliance' and GoldIntelData.cartRev > 0)") is None
    if os.environ.get("GI_REGEN_FIXTURE") == "1":
        FIXTURE.write_text(text, encoding="utf-8")
    # the committed fixture the Lua tests load is this file (prices aside)
    def lines_only(t: str) -> str:            # the per-row trust fields (cartcheck/trustexport) depend on the clock
        return re.sub(r',(cf|fl|vd|ag|ob|th|pv)=("[^"]*"|-?[\d.]+)', "", t)
    assert lines_only(cart_of(FIXTURE)) == lines_only(cart), \
        "tools/addon_test/fixtures/cart_houses_data.lua is stale: GI_REGEN_FIXTURE=1"


def test_send_with_fit_on_sends_the_split_and_off_restores(env):
    app, w, out = env
    call(app, "POST", "/api/cart", {"items": LINES, "seen": []})
    # capital 3,000c: best return first. Expected from cartalloc.allocate on the same lines (verified below)
    view = call(app, "GET", "/api/cart")
    lines = [{"k": c["k"], "q": c["q"], "max": c["max"], "p": c["profit_unit"]} for c in view["items"]]
    plan = allocate(lines, 3000, "best")
    want = {ln["k"]: ln["n"] for ln in plan["lines"]}
    assert sum(ln["n"] * ln["max"] for ln in plan["lines"]) <= 3000
    r = send(app, w, {"items": view["items"], "seen": [c["k"] for c in view["items"]], "base_rev": view["rev"],
                      "fit": {"on": True, "mode": "best", "house": "all", "capital": "30s"}})
    assert r["fit_sent"]["capital"] == 3000 and r["fit_sent"]["lines"] == 5
    cart = cart_of(out)
    for ln in LINES:
        n = want[ln["k"]]
        row = re.search(r'\{k="%s",[^}]*\}' % ln["k"], cart).group(0)
        if n < ln["q"]:
            assert f"q={n}," in row and f"q0={ln['q']}" in row, row
        else:
            assert f"q={ln['q']}," in row and "q0=" not in row, row
    text = out.read_text(encoding="utf-8")
    assert "cartFit={" in text and "capital=3000" in text
    # the game reads q / q0 as numbers
    assert run_lua(text, "for _, c in ipairs(GoldIntelData.cart) do assert(type(c.q) == 'number') end") is None
    # the app's cart itself keeps its quantities
    assert [c["q"] for c in call(app, "GET", "/api/cart")["items"]] == [ln["q"] for ln in LINES]
    # Send to game with the option off: the full quantities again
    view = call(app, "GET", "/api/cart")
    r = send(app, w, {"items": view["items"], "seen": [c["k"] for c in view["items"]], "base_rev": view["rev"]})
    assert r["fit_sent"] is None
    cart = cart_of(out)
    assert "q0=" not in cart and "cartFit=" not in out.read_text(encoding="utf-8")
    for ln in LINES:
        assert re.search(r'\{k="%s",id=\d+,q=%d,' % (ln["k"], ln["q"]), cart)


def test_fit_split_counts_what_was_bought(env):
    app, w, out = env
    call(app, "POST", "/api/cart", {"items": LINES[:1], "seen": []})
    app.services().repo.set_setting("cart.bought", {"cA1": 5})
    app.services().repo.commit()
    view = call(app, "GET", "/api/cart")
    # 15 left x 120c; capital 600c -> 5 more: the game gets q = 5 bought + 5 = 10 of 20
    send(app, w, {"items": view["items"], "seen": ["cA1"], "base_rev": view["rev"], "fit": {"on": True, "capital": "6s"}})
    row = re.search(r'\{k="cA1",[^}]*\}', cart_of(out)).group(0)
    assert "q=10," in row and "q0=20" in row and "bought=5" in row, row


def test_a_line_edited_after_the_split_goes_back_to_its_own_quantity():
    rows = [{"k": "a", "q": 12}, {"k": "b", "q": 4}]
    snap = {"q": {"a": [10, 3], "b": [4, 1]}}
    assert apply_snapshot(rows, snap) == 1
    assert rows == [{"k": "a", "q": 12}, {"k": "b", "q": 1, "q0": 4}]
    assert apply_snapshot([{"k": "a", "q": 5}], {"q": {"a": [5, 5]}}) == 0      # the whole line fits: no q0
    assert apply_snapshot([{"k": "a", "q": 5}], None) == 0


def test_apply_to_cart_stores_the_split_and_restore_puts_it_back(env):
    app, w, out = env
    call(app, "POST", "/api/cart", {"items": LINES[:2], "seen": []})
    view = call(app, "GET", "/api/cart")
    # what the page's Apply to cart posts: q = the split, q0 = the line's own (a line given 0 keeps q0)
    items = [{**view["items"][0], "q": 4, "q0": 20}, {**view["items"][1], "q": 0, "q0": 10}]
    r = call(app, "POST", "/api/cart", {"items": items, "seen": ["cA1", "cA2"], "base_rev": view["rev"]})
    assert r["dropped"] == []
    got = {c["k"]: c for c in r["items"]}
    assert (got["cA1"]["q"], got["cA1"]["q0"]) == (4, 20) and (got["cA2"]["q"], got["cA2"]["q0"]) == (0, 10)
    assert w.quick_once()["state"] == "ok"
    cart = cart_of(out)
    assert re.search(r'k="cA1",id=2589,q=4,[^}]*q0=20', cart) and re.search(r'k="cA2",id=2592,q=0,[^}]*q0=10', cart)
    # q=0 without q0 is still refused (quantity at least 1)
    r = call(app, "POST", "/api/cart", {"items": [{**LINES[2], "q": 0}], "seen": []})
    assert {c["k"]: c["q"] for c in r["items"]}["cN1"] == 1
    r = call(app, "POST", "/api/cart", {"items": [], "remove": ["cN1"]})
    # Restore full quantities: q = q0, no q0
    view = call(app, "GET", "/api/cart")
    items = [{k: v for k, v in c.items() if k != "q0"} | {"q": c.get("q0") or c["q"]} for c in view["items"]]
    r = call(app, "POST", "/api/cart", {"items": items, "seen": [c["k"] for c in view["items"]], "base_rev": view["rev"]})
    assert {c["k"]: (c["q"], c.get("q0")) for c in r["items"]} == {"cA1": (20, None), "cA2": (10, None)}


def test_send_with_fit_on_and_no_capital_sends_the_full_quantities(env):
    """TAB-APPC-002: Fit on with no capital saved or typed: nothing to divide. The game gets the full
    quantities, never a 0 for every line."""
    app, w, out = env
    call(app, "POST", "/api/cart", {"items": LINES, "seen": []})
    view = call(app, "GET", "/api/cart")
    assert call(app, "GET", "/api/cart/allocation")["source"] == "none"
    r = send(app, w, {"items": view["items"], "seen": [c["k"] for c in view["items"]], "base_rev": view["rev"],
                      "fit": {"on": True, "mode": "best", "house": "all"}})
    assert r["fit_sent"] is None
    cart = cart_of(out)
    for ln in LINES:
        row = re.search(r'\{k="%s",[^}]*\}' % ln["k"], cart).group(0)
        assert f"q={ln['q']}," in row and "q0=" not in row, row
