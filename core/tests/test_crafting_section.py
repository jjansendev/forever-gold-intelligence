"""In-game Crafting & planner tab (P5-04): the `crafting` section (companion/ingame/crafting.py) and
TabCraft.lua. The section must show the same ids with the same numbers as the dashboard's API
(/api/crafting, /api/leveling), carry the trust fields (shopping lines: basis and age), stay capped
and within its size budget; the tab must show the character's own most profitable crafts, the level
plan and its shopping list, and make AH requests only one per press. SYNTHETIC ids and prices."""
import json

import ingame_harness as H
import pytest
from goldintel.api.server import App
from goldintel.companion import ingame
from goldintel.companion.ingame import crafting
from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.market.history import DAY_MS
from goldintel.markets import canonical_market
from goldintel.services import Services
from goldintel.sources.hub import import_recipe_catalog

NOW = H.NOW_MS
needs_lua = pytest.mark.skipif(not H.luarun.find_lib(), reason="liblua 5.4 not installed")
HO, NE = "forever.us.pvp.horde", "forever.us.pvp.neutral"
DUST, ESS, WOOD, ROD, WAND, BAR, BOLT, FORMULA = 9_600_001, 9_600_002, 4470, 9_600_004, 9_600_005, 9_600_006, 9_600_007, 9_600_008
ME, ALT = "Tester", "Alt"          # the mock client's player is "Tester"


def build(path=":memory:"):
    repo = SQLiteRepository(path)
    for f in ("horde", "neutral"):
        repo.upsert_market(canonical_market("us", "pvp", f))
    ing = IngestService(repo, clock=lambda: NOW)
    for d in range(5, -1, -1):
        for m, mul in ((HO, 1), (NE, 2)):
            prices = {DUST: 50, ESS: 400, WOOD: 40, ROD: 5000, WAND: 300, BAR: 100, BOLT: 900, FORMULA: 3000}
            obs = [{"item_id": i, "quantity": 20 if i not in (ROD, WAND, BOLT) else 2, "unit_buyout": p * mul + k,
                    "auction_ref": f"{m}{d}{i}{k}"} for i, p in prices.items() for k in range(4)]
            for h, keep in ((3, obs), (2, [o for o in obs if o["item_id"] not in (ROD, BOLT) or o["unit_buyout"] % 4 >= 2])):
                # two scans an hour apart: the cheap rods and bolts sell in between (demand)
                ing.import_bytes("addon", json.dumps({"observed_at": NOW - d * DAY_MS - h * 3_600_000, "complete": True,
                                                      "observations": keep}).encode(), parser="json", market_id=m, scope="all")
    import_recipe_catalog(repo, {"format": 1, "build": "test", "items": {
        str(WOOD): {"name": "Simple Wood", "buy": 38, "sell": 7}, str(WAND): {"name": "Lesser Wand", "sell": 100},
        str(ROD): {"name": "Dusty Rod", "sell": 20}, str(FORMULA): {"name": "Formula: Shiny"},
        str(DUST): {"name": "Dust"}, str(ESS): {"name": "Essence"}, str(BAR): {"name": "Bar"}, str(BOLT): {"name": "Bolt"}},
        "recipes": [
            {"id": 1, "name": "Dusty Rod", "skill": 333, "profession": "Enchanting", "reagents": [[DUST, 1], [WOOD, 1]],
             "makes": [ROD, 1], "orange": 1, "yellow": 30, "green": 40, "grey": 50, "learn": "auto"},
            {"id": 2, "name": "Lesser Wand", "skill": 333, "profession": "Enchanting", "reagents": [[ESS, 1], [WOOD, 1]],
             "makes": [WAND, 1], "orange": 1, "yellow": 60, "green": 80, "grey": 100, "learn": "trainer"},
            {"id": 3, "name": "Shiny Enchant", "skill": 333, "profession": "Enchanting", "reagents": [[ESS, 3]],
             "makes": None, "orange": 40, "yellow": 70, "green": 85, "grey": 100, "learn": "item",
             "teach_item": FORMULA, "teach_skill": 40},
            {"id": 5, "name": "Bolts", "skill": 202, "profession": "Engineering", "reagents": [[BAR, 2]],
             "makes": [BOLT, 1], "orange": 1, "yellow": 40, "green": 60, "grey": 80, "learn": "auto"},
        ]})
    ench, eng = repo.profession_id("Enchanting"), repo.profession_id("Engineering")
    repo.upsert_recipe(recipe_id=1, name="Dusty Rod", profession_id=ench, reagents=[(DUST, 1), (WOOD, 1)],
                       outputs=[(ROD, 1, 1)], source="test", verification="confirmed")
    repo.upsert_recipe(recipe_id=2, name="Lesser Wand", profession_id=ench, reagents=[(ESS, 1), (WOOD, 1)],
                       outputs=[(WAND, 1, 1)], source="test", verification="confirmed")
    repo.upsert_recipe(recipe_id=5, name="Bolts", profession_id=eng, reagents=[(BAR, 2)],
                       outputs=[(BOLT, 1, 1)], source="test", verification="confirmed")
    me = repo.upsert_character(ME, "us", faction="horde")
    alt = repo.upsert_character(ALT, "us", faction="horde")
    repo.set_profession(me, ench, 20, 75, NOW)
    repo.set_profession(alt, eng, 50, 75, NOW)
    repo.set_known_recipes(me, [1, 2], NOW)
    repo.set_known_recipes(alt, [5], NOW)
    repo.commit()
    svc = Services(repo, clock=lambda: NOW)
    svc.refresh_rollups(NOW - 10 * DAY_MS)
    return svc


HOUSES = {"horde": HO, "neutral": NE}


@pytest.fixture(scope="module")
def svc():
    return build()


def section(svc, **kw):
    ext, _ = ingame.build_sections(svc, NOW, kw.pop("houses", HOUSES), {}, [("crafting", crafting)], strict=True)
    return ext["crafting"]


def test_section_shape_trust_and_my_recipes(svc):
    sec = section(svc)
    assert sec["v"] == crafting.VERSION and sec["t"] == NOW // 1000
    assert [c["n"] for c in sec["chars"]] == [ALT, ME]                  # by name: Alt = 1, Tester = 2
    rows = {r["id"]: r for r in sec["houses"]["horde"]["rows"]}
    assert set(rows) == {"craft:1", "craft:2", "craft:5"}
    rod = rows["craft:1"]
    assert rod["k"] == [2] and rod["pr"] == "Enchanting" and rod["item"] == ROD and rod["n"] == "Dusty Rod"
    assert rows["craft:5"]["k"] == [1]
    assert rod["p"] > 0 > rows["craft:2"]["p"]                            # rod pays, the wand doesn't
    # trust on every row; the cart limit is the dashboard's rule: 5% over the AH price
    for r in rows.values():
        assert isinstance(r["cf"], int) and "fl" in r
    dust = next(m for m in rod["m"] if m[0] == DUST)
    raw = next(x for x in svc.crafting(HO)["all"] if x["recipe_id"] == 1)
    unit = next(x["unit_cost"] for x in raw["reagents"] if x["item_id"] == DUST)
    assert dust[1] == 1 and dust[2] == -(-unit * 105 // 100) and dust[3] == 0
    prof = {p["pr"]: p for p in sec["houses"]["horde"]["prof"]}
    assert prof["Enchanting"]["n"] == 2 and prof["Enchanting"]["ok"] == 1 and prof["Enchanting"]["bad"] == 1
    # plans: one per character and profession, to the next rank cap, at the character's house
    plans = {p["id"]: p for p in sec["plans"]}
    assert set(plans) == {"lv:1:Enchanting", "lv:2:Engineering"}         # character ids: Tester 1, Alt 2
    p = plans["lv:1:Enchanting"]
    assert p["ch"] == 2 and p["h"] == "horde" and p["s0"] == 20 and p["s1"] == 75 and p["ok"] == 1
    assert p["cr"] == crafting.CREDIT
    # shopping lines carry basis and age (acceptance: P5-04)
    for s in p["shop"]["rows"]:
        assert "cf" in s and "fl" in s
        if s["src"] == "a":
            assert "ag" in s and not s["fl"].startswith(("X", "V"))      # an AH price, with its age
    wood = next(s for s in p["shop"]["rows"] if s["item"] == WOOD)
    assert wood["src"] == "v" and wood["fl"].startswith("V")
    assert H.datafile.to_lua(sec)                                         # writable as Lua (no None in lists)


def assert_parity(app, sec, houses, svc=None):
    """Every row of the section against the dashboard's routes (App.dispatch: the real handlers). The
    route sends the page's lists (top 50 each, 150 unprofitable), not "all": a row past those is checked
    against the service call the route makes (svc.crafting), when svc is given."""
    for kind, market in houses.items():
        res = app.dispatch("GET", "/api/crafting", {"market": market}, b"")
        api = {}
        for key in ("best_immediate", "best_bulk", "best_low_capital", "best_high_capital", "unprofitable"):
            for r in res.get(key) or []:
                api[f"craft:{r['recipe_id']}"] = r
        full = {f"craft:{r['recipe_id']}": r for r in svc.crafting(market)["all"]} if svc else {}
        rows = sec["houses"][kind]["rows"]
        assert not rows or any(r["id"] in api for r in rows)
        for r in rows:
            a = api.get(r["id"]) or full[r["id"]]
            assert (r["c"], r["r"], r["p"]) == (a["material_cost"], a["net_revenue"], a["profit"]), r["id"]
            assert r["cf"] == round(a["conf"] * 100) and r["pr"] == a["profession"]
    n = 0
    for p in sec["plans"]:
        cid = p["id"].split(":")[1]
        d = app.dispatch("GET", "/api/leveling", {"market": houses[p["h"]], "character": cid, "profession": p["pr"],
                                                  "target": str(p["s1"]), "credit": crafting.CREDIT,
                                                  "objective": crafting.OBJECTIVE}, b"")
        pl = d["plan"]
        assert (p["tot"], p["mat"], p["lc"], p["gr"], p["cd"], p["net"]) == (
            pl["total_cost"], pl["materials_cost"], pl["learn_cost"], pl["gross_cost"], pl["credit_total"], pl["net_cost"])
        legs = {f"lv:{cid}:{p['pr']}:{x['recipe_id']}:{x['skill_from']}": x for x in pl["legs"]}
        assert len(p["legs"]["rows"]) == min(len(legs), crafting.MAX_LEGS[0])
        for r in p["legs"]["rows"]:
            x = legs[r["id"]]
            n += 1
            if x.get("kind") == "gather":
                assert r["gt"] == 1
                continue
            assert (r["s1"], r["x"], r["c"], r["g"], r["cr"], r["p"]) == (
                x["skill_to"], x["expected_crafts"], x["cost_per_craft"], x["gross_cost"], x["credit_total"], x["expected_cost"])
            if x.get("made"):
                m = x["made"]
                assert r["item"] == m["item_id"] and r["cp"] == round(m["counted"])
                assert r.get("mv") == ((m.get("vendor") or {}).get("value") and round(m["vendor"]["value"]))
                assert r.get("ma") == ((m.get("ah") or {}).get("value") and round(m["ah"]["value"]))
                de = m.get("de") or {}
                assert r.get("md") == (round(de["value"]) if de.get("eligible") and de.get("value") else None)
                assert r.get("u") == {"vendor": "v", "ah": "a", "de": "d"}.get(m.get("used"))
        shop = {f"lvbuy:{cid}:{p['pr']}:{s['item_id']}": s for s in d["shopping"]}
        for r in p["shop"]["rows"]:
            s = shop[r["id"]]
            n += 1
            assert (r["b"], r["h"], r["u"], r["c"]) == (s["buy"], s["have"], round(s["unit"] or 0), round(s["cost"]))
            assert r["cf"] == round(s["conf"] * 100) and (s["age"] is None or r["ag"] == s["age"] // 60)
    return n


def test_same_ids_same_numbers_as_the_api(tmp_path):
    """Parity: the dashboard's routes and the section, same DB, same clock."""
    path = str(tmp_path / "craft.db")
    sec = section(build(path))
    assert all(sec["houses"][k]["rows"] for k in HOUSES) and sec["plans"]
    assert assert_parity(App(path, clock=lambda: NOW), sec, HOUSES) > 4


def test_cap_per_profession_and_the_size_budget(svc, monkeypatch):
    monkeypatch.setattr(crafting, "PER_PROFESSION", (1,))
    rows = section(svc)["houses"]["horde"]
    # one per profession overall plus one per character and profession: Rod (both), Bolts (both); the wand is cut
    assert {r["id"] for r in rows["rows"]} == {"craft:1", "craft:5"} and rows["total"] == 3
    # over the budget: smaller caps, then shorter plans
    monkeypatch.setattr(crafting, "PER_PROFESSION", (10, 1))
    monkeypatch.setattr(crafting, "BUDGET", 1)
    sec = crafting.build(ingame.Context(svc=svc, now=NOW, houses=dict(HOUSES), data={}))
    assert len(sec["houses"]["horde"]["rows"]) == 2
    assert all(len(p["legs"]["rows"]) <= crafting.MAX_LEGS[1] for p in sec["plans"])


def test_over_budget_builds_crafting_and_plans_once_per_house(svc, monkeypatch):
    """GB-183: the smaller caps of an over-budget section reuse the house's crafting result and the planner's
    answers (were up to 3 crafting builds per house and the planner twice); the section is unchanged."""
    from collections import Counter
    calls: Counter = Counter()
    for name in ("crafting", "leveling"):
        f = getattr(Services, name)

        def w(self, *a, _f=f, _n=name, **k):
            calls[_n] += 1
            return _f(self, *a, **k)
        monkeypatch.setattr(Services, name, w)
    monkeypatch.setattr(crafting, "PER_PROFESSION", (10, 6, 1))
    within = crafting.build(ingame.Context(svc=svc, now=NOW, houses=dict(HOUSES), data={}))
    plans = calls["leveling"]
    assert calls["crafting"] == len(HOUSES) and plans >= 1
    calls.clear()
    monkeypatch.setattr(crafting, "BUDGET", 1)                  # every smaller cap, then the shorter plans
    over = crafting.build(ingame.Context(svc=svc, now=NOW, houses=dict(HOUSES), data={}))
    assert calls["crafting"] == len(HOUSES) and calls["leveling"] == plans
    assert len(over["houses"]["horde"]["rows"]) < len(within["houses"]["horde"]["rows"])
    # the same answer as building each cap from scratch
    monkeypatch.setattr(crafting, "PER_PROFESSION", (1,))
    monkeypatch.setattr(crafting, "MAX_LEGS", (crafting.MAX_LEGS[1],))
    monkeypatch.setattr(crafting, "MAX_SHOP", (crafting.MAX_SHOP[1],))
    monkeypatch.setattr(crafting, "BUDGET", 10 ** 9)
    assert crafting.build(ingame.Context(svc=svc, now=NOW, houses=dict(HOUSES), data={})) == over


def test_next_rank_cap():
    assert [crafting.next_cap(s) for s in (1, 74, 75, 133, 299, 300)] == [75, 75, 150, 150, 300, None]


@needs_lua
def test_tab_shows_my_crafts_plan_and_shopping_and_one_press_per_search(svc, tmp_path):
    p = H.write_file(tmp_path, [("crafting", crafting)], svc=svc, houses=HOUSES)
    snap = H.render_tab(p, "TabCraft")
    assert snap["state"] == "ok" and not snap["errors"], snap
    crafts = snap["tables"][0]
    names = [r[0] for r in crafts["rows"]]
    assert names == ["Dusty Rod", "Lesser Wand"]                         # mine (Tester), best first; Alt's Bolts hidden
    assert "top 3 of 3" not in snap["header"]
    script = '''return function(ns, snap)
      local pg = ns.shell.page("TabCraft")
      local out = {}
      -- Mats: the AH materials of 5 crafts into the cart; not a press, no AH request
      local n = #MOCK.calls
      pg.crafts.lines[1].buttons[1]:Click()
      local q = {}
      for _, c in ipairs(GoldIntelDB.cartAdd or {}) do q[tostring(c.id)] = c.q end
      out.cart = q; out.matsCalls = #MOCK.calls - n
      -- all characters
      pg.mineChip:Click(); ns.shell.refresh()
      out.all = #pg.crafts:Snapshot().rows
      -- the level plan and its shopping list
      pg.tabs:Select(2); ns.shell.refresh()
      out.legs = pg.legs:Snapshot().rows
      out.summary = pg.summary:GetText()
      pg.tabs:Select(3); ns.shell.refresh()
      out.shop = pg.shop:Snapshot().rows
      fire("AUCTION_HOUSE_SHOW"); out.page = ns.shell.current(); ns.shell.go("TabCraft"); ns.shell.refresh()
      local win = _G.GoldIntelFrame
      out.bar = win.bar.main:GetText()
      n = #MOCK.calls
      win.bar.main:Click()
      out.barCalls = #MOCK.calls - n
      out.bar2 = win.bar.main:GetText()
      n = #MOCK.calls
      pg.shop.lines[1].buttons[2]:Click()
      out.searchCalls = #MOCK.calls - n
      return out
    end'''
    snap = H.render_tab(p, "TabCraft", script=script)
    s = snap["script"]
    assert s["matsCalls"] == 0 and s["cart"] == {str(DUST): 5, str(WOOD): 5}   # 5 crafts, priced on the AH here
    assert s["all"] == 3
    assert s["legs"] and s["legs"][0][0] == "20-" + s["legs"][0][0].split("-")[1]
    assert "Enchanting 20 -> 75" in H_strip(s["summary"]) and "net" in s["summary"]
    assert any("vendor" in r for r in map(" ".join, s["shop"]))
    assert s["bar"].startswith("Search: ") and s["barCalls"] == 1
    assert s["searchCalls"] == 1


def H_strip(t):
    import re
    return re.sub(r"\|c[0-9a-fA-F]{8}|\|r", "", t or "")


@needs_lua
def test_states_and_the_full_data_file(svc, tmp_path):
    p = H.write_file(tmp_path, [("crafting", crafting)], svc=svc, full=True)
    data = (tmp_path / H.datafile.FILE).read_text(encoding="utf-8")
    assert "crafting=" in data
    snap = H.render_tab(p, "TabCraft")
    assert snap["state"] == "ok" and not snap["errors"]
    # no section: the framework's message
    p2 = H.write_file(tmp_path, [], svc=svc)
    assert H.render_tab(p2, "TabCraft")["state"] == "missing"
