"""Divide the cart by the available capital (cartalloc.py, the app) and its twin in game (CartFit.lua):
the hand-worked cases in fixtures/cart_alloc_cases.json, the same results from both, and the
/api/cart/allocation view (saved capital minus reserve, an override, per house, the data file's p / cap)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from goldintel.cartalloc import allocate, plan_cart

ROOT = Path(__file__).resolve().parents[2]
CASES = json.loads((Path(__file__).parent / "fixtures" / "cart_alloc_cases.json").read_text(encoding="utf-8"))["cases"]
sys.path.insert(0, str(ROOT / "tools"))
import luarun  # noqa: E402


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_python_matches_the_hand_worked_case(case):
    r = allocate(case["lines"], case["capital"], case["mode"])
    assert [ln["n"] for ln in r["lines"]] == case["n"]
    assert [ln["state"] for ln in r["lines"]] == case["states"]
    assert r["spent"] == case["spent"] == sum(ln["n"] * ln["max"] for ln in r["lines"])
    assert r["spent"] <= max(0, case["capital"]), "never more than the capital"
    assert all(0 <= ln["n"] <= ln["q"] for ln in r["lines"]), "never more than a line's quantity"
    assert r["left"] == r["capital"] - r["spent"]


def _lua_results(cases, out: Path) -> list[str]:
    from goldintel.companion.datafile import to_lua
    src = (f"local CASES = {to_lua([{'lines': c['lines'], 'capital': c['capital'], 'mode': c['mode']} for c in cases])}\n"
           f"local f = assert(loadfile({str(ROOT / 'addon' / 'GoldIntel' / 'CartFit.lua')!r}))\n"
           "local ns = { data = {} }\nf('GoldIntel', ns)\n"
           f"local fh = assert(io.open({str(out)!r}, 'w'))\n"
           "for _, c in ipairs(CASES) do\n"
           "  local r = ns.cartAllocate(c.lines, c.capital, c.mode)\n"
           "  local n, st = {}, {}\n"
           "  for i, l in ipairs(r.lines) do n[i] = string.format('%d', l.n); st[i] = l.state end\n"
           "  fh:write(table.concat(n, ','), '|', string.format('%d', r.spent), '|', table.concat(st, ';'), '|', r.mode, '\\n')\n"
           "end\nfh:close()\n")
    L = luarun.Lua()
    try:
        err = L.run(src.encode(), "cartalloc_parity")
    finally:
        L.close()
    assert err is None, err
    return out.read_text(encoding="utf-8").splitlines()


@pytest.mark.skipif(luarun.find_lib() is None, reason="no liblua")
def test_lua_twin_gives_identical_results(tmp_path):
    lua = _lua_results(CASES, tmp_path / "lua.out")
    assert len(lua) == len(CASES)
    for c, line in zip(CASES, lua):
        r = allocate(c["lines"], c["capital"], c["mode"])
        py = (",".join(str(ln["n"]) for ln in r["lines"]) + f"|{r['spent']}|" + ";".join(ln["state"] for ln in r["lines"])
              + "|" + r["mode"])
        assert line == py, c["name"]


def test_best_return_first_math():
    # ratios 0.5 (a), 0.5 (b), 0.1 (c): a then b (tie: cart order), then c; 1000 = 5x100 + 2x200 + 1x100
    r = allocate([{"k": "a", "q": 5, "max": 100, "p": 50}, {"k": "b", "q": 5, "max": 200, "p": 100},
                  {"k": "c", "q": 5, "max": 100, "p": 10}], 1000, "best")
    assert [ln["n"] for ln in r["lines"]] == [5, 2, 1] and r["left"] == 0


def test_proportional_is_one_factor_rounded_down():
    # total 10x100 + 3x1000 = 4000; capital 2000: f = 1/2: 5 of 10, floor(1.5) = 1 of 3
    r = allocate([{"k": "a", "q": 10, "max": 100, "p": None}, {"k": "b", "q": 3, "max": 1000, "p": None}], 2000, "prop")
    assert [ln["n"] for ln in r["lines"]] == [5, 1] and r["spent"] == 1500 and r["total"] == 4000


def test_negative_capital_and_bad_values_are_zero():
    r = allocate([{"k": "a", "q": "x", "max": None, "p": True}, {"k": "b", "q": 2, "max": 10}], -50, "best")
    assert r["capital"] == 0 and [ln["n"] for ln in r["lines"]] == [0, 0]
    assert [ln["state"] for ln in r["lines"]] == ["done", "none"]


def test_plan_cart_bought_counts_and_houses():
    items = [{"k": "a", "id": 1, "name": "A", "q": 10, "bought": 4, "max": 100, "profit_unit": 30, "from": "horde", "group": "flip"},
             {"k": "b", "id": 2, "name": "B", "q": 2, "bought": 0, "max": 500, "profit_unit": None, "from": "neutral", "group": "cross"},
             {"k": "c", "id": 3, "name": "C", "q": 1, "bought": 0, "max": 50, "profit_unit": 5, "from": "vendor", "group": "vendor"}]
    r = plan_cart(items, 1000, "best", "all")
    by = {ln["k"]: ln for ln in r["lines"]}
    assert by["a"]["q"] == 6 and by["a"]["n"] == 6, "the remaining 6 of 10"
    # a 600 (ratio .3), c 50 (ratio .1): 350 left; b (no estimate) 500 each: none
    assert by["c"]["n"] == 1 and by["b"]["n"] == 0 and r["spent"] == 650
    assert [h["house"] for h in r["houses"]] == ["neutral", "horde", "vendor"]
    assert {h["house"]: h["spent"] for h in r["houses"]} == {"neutral": 0, "horde": 600, "vendor": 50}
    only = plan_cart(items, 1000, "best", "neutral")
    assert [ln["k"] for ln in only["lines"]] == ["b"] and only["lines"][0]["n"] == 2


def test_allocation_route_saved_capital_minus_reserve_and_override(tmp_path):
    from goldintel.api.server import App, ApiError
    from goldintel.db.repository import SQLiteRepository
    db = str(tmp_path / "c.db")
    SQLiteRepository(db).migrate()
    app = App(db)
    s = app.services()
    s.repo.set_setting("cart", [
        {"k": "a", "id": 2589, "q": 10, "max": 100, "from": "horde", "to": "neutral", "sell": 300, "group": "cross", "profit": 50, "name": "Linen"},
        {"k": "b", "id": 2772, "q": 5, "max": 1000, "from": "horde", "to": "", "sell": 0, "group": "item", "name": "Ore"}])
    s.repo.set_setting("cart.bought", {"a": 2})
    s.repo.set_setting("capital", 3000)
    s.repo.set_setting("reserve", 1000)
    s.repo.commit()
    r = app.dispatch("GET", "/api/cart/allocation", {}, b"")
    assert r["source"] == "saved" and r["capital"] == 2000 and r["reserve"] == 1000
    by = {ln["k"]: ln for ln in r["lines"]}
    assert by["a"]["n"] == 8 and by["a"]["q"] == 8, "8 left after 2 bought: 800"
    assert by["b"]["n"] == 1 and r["spent"] == 1800                 # no estimate: last, 1 of 5 fits in 1200
    r = app.dispatch("GET", "/api/cart/allocation", {"capital": "1g", "mode": "prop"}, b"")
    assert r["source"] == "override" and r["capital"] == 10000 and r["spent"] == 800 + 5000
    with pytest.raises(ApiError):
        app.dispatch("GET", "/api/cart/allocation", {"mode": "all-in"}, b"")
    with pytest.raises(ApiError):
        app.dispatch("GET", "/api/cart/allocation", {"capital": "-5g"}, b"")
    s.repo.set_setting("capital", None)
    s.repo.commit()
    r = app.dispatch("GET", "/api/cart/allocation", {}, b"")
    assert r["source"] == "none" and r["capital"] == 0 and r["spent"] == 0


def test_data_file_carries_profit_per_unit_and_reserve(tmp_path):
    from goldintel.companion import datafile
    from goldintel.db.repository import SQLiteRepository
    from goldintel.services import Services
    db = str(tmp_path / "d.db")
    repo = SQLiteRepository(db)
    repo.migrate()
    svc = Services(repo)
    repo.set_setting("cart", [
        {"k": "a", "id": 2589, "q": 10, "max": 100, "from": "horde", "to": "neutral", "sell": 300, "group": "cross", "profit": 50},
        {"k": "b", "id": 2772, "q": 5, "max": 1000, "from": "horde", "to": "", "sell": 0, "group": "item"}])
    repo.set_setting("reserve", 12345)
    repo.commit()
    d = datafile.user_state(svc, 1_800_000_000)
    rows = {r["k"]: r for r in d["cart"]}
    assert rows["a"]["p"] == 50 and "p" not in rows["b"], "no estimate: no p"
    assert d["cap"] == {"reserve": 12345}
    assert "cap" in datafile.USER_KEYS and datafile.SHAPE["cap"] is dict
