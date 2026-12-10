"""In-game "Deals & flips" tab (audit P5-03): companion/ingame/deals.py + addon/GoldIntel/TabDeals.lua.

The section must show the dashboard's rows: the same ids and the same numbers as the API routes the
Flip & trade pages call (/api/flips, /api/cross-ah, /api/vendor-flips) on the same database, with the
trust fields; capped per house with "top N of M"; one AH request per press (Search), none from Cart or
a row click. Also the quick-write age gap of the core lists (rows carry `ob`, their observation time).

Data: tools/make_sample_db.py (SYNTHETIC: item ids 9000001+) plus vendor prices, so every list has rows.
The real-database parity check runs only when GI_DEALS_DB names a COPY of a realistic database (it is
never modified here beyond what the app itself writes).
"""
import json
import math
import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ingame_harness as H

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from make_sample_db import build as sample_db

from goldintel.api.server import App
from goldintel.companion import datafile
from goldintel.companion import trustexport as TX
from goldintel.companion.ingame import deals
from goldintel.db.repository import SQLiteRepository, now_ms
from goldintel.services import Services

HORDE, NEUTRAL = "forever.us.pvp.horde", "forever.us.pvp.neutral"
HOUSES = {"horde": HORDE, "neutral": NEUTRAL}
needs_lua = pytest.mark.skipif(not H.luarun.find_lib(), reason="liblua 5.4 not installed")


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    """(db path, now ms): the sample market with listings under vendor price and vendor stock that sells."""
    path = sample_db(str(tmp_path_factory.mktemp("deals") / "s.db"))
    now = now_ms()
    repo = SQLiteRepository(path)
    repo.conn.execute("UPDATE item SET vendor_sell=1000 WHERE item_id=9000001")      # AH -> vendor
    npc = repo.query("SELECT npc_id FROM vendor")[0]["npc_id"]
    for iid in (9000001, 9000002, 9000005, 9000006, 9000007, 9000008):               # vendor -> AH
        repo.conn.execute("INSERT INTO vendor_price VALUES (?,?,?,?,?,?,?)", (npc, iid, 10, 1, 0, now - 1000, "addon"))
    repo.commit()
    repo.close()
    return path, now


def services(world):
    path, now = world
    return Services(SQLiteRepository(path), clock=lambda: now)


def section(world, **kw):
    svc = services(world)
    data = H.build_data([("deals", deals)], svc=svc, now_ms=world[1], houses=HOUSES, **kw)
    return data["ext"]["deals"], data


def api(world, path, **q):
    """What the dashboard gets: the route's JSON."""
    app = App(world[0], clock=lambda: world[1])
    return json.loads(json.dumps(app.dispatch("GET", path, q, b""), default=str))


def plain(s):
    return re.sub(r"\|c[0-9a-fA-F]{8}|\|r", "", s or "")


def money(c):
    """ns.money (Data.lua) without the colour codes."""
    c = math.floor(c + 0.5)
    g, s, cc = c // 10000, c // 100 % 100, c % 100
    parts = ([f"{g}g"] if g else []) + ([f"{s}s"] if s else [])
    if cc or not parts:
        parts.append(f"{cc}c")
    return " ".join(parts)


def trust_of(o, basis="basis"):
    return TX.row_fields({**o, "basis": o.get(basis)})


# ── the payload ────────────────────────────────────────────────────────────
def test_every_house_has_the_four_lists_with_ids_items_and_trust(world):
    sec, data = section(world)
    assert sec["v"] == deals.VERSION == 1 and sec["t"] == world[1] // 1000 and sec["st"] == "balanced"
    assert set(sec["houses"]) == {"horde", "neutral"}
    h = sec["houses"]["horde"]
    assert set(h) == {"flips", "cross", "tovendor", "fromvendor"}
    assert all(h[k]["rows"] for k in h), {k: len(v["rows"]) for k, v in h.items()}
    prefix = {"flips": "flip:", "cross": "cross:", "tovendor": "vendor:", "fromvendor": "vendor_ah:"}
    for lists in sec["houses"].values():
        for k, L in lists.items():
            for r in L["rows"]:
                assert r["id"].startswith(prefix[k]) and isinstance(r["item"], int) and r["n"]
                assert {"cf", "fl"} <= set(r) and 0 <= r["cf"] <= 100 and isinstance(r["ag"], int)
                assert all(re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key) for key in r)       # Lua identifiers
    # nothing written outside ext.deals
    assert set(data) == set(H.core_file()) and data["markets"]["horde"]["deals"] == []


def test_rows_are_the_apis_rows_with_the_same_numbers(world):
    """Parity: for the same database, each id has exactly the API's numbers and trust fields."""
    sec, _ = section(world)
    h, n = sec["houses"]["horde"], sec["houses"]["neutral"]

    fl = api(world, "/api/flips", market=HORDE, strategy="balanced")
    want = [o for o in fl["opportunities"] if not o.get("demoted")]
    assert [r["id"] for r in h["flips"]["rows"]] == [f"flip:{o['item_key']}" for o in want][:deals.LIMITS["flips"]]
    for r, o in zip(h["flips"]["rows"], want):
        assert (r["b"], r["u"], r["c"], r["s"], r["p"], r["ct"]) == (
            o["buy_below"], o["units_available"], o["acquisition_cost"], o["expected_resale_unit"],
            o["expected_net_profit"], o["ah_cut_total"])
        assert r["r"] == round(o["roi"], 4) and r.get("ds") == o.get("est_days_to_sell")
        assert {k: r.get(k) for k in ("cf", "fl", "ag", "vd")} == {k: trust_of(o).get(k) for k in ("cf", "fl", "ag", "vd")}

    for kind, rows in (("horde", h["cross"]["rows"]), ("neutral", n["cross"]["rows"])):
        cx = api(world, "/api/cross-ah", market=HOUSES[kind], min_roi="0.15")["opportunities"]
        assert cx and [r["id"] for r in rows] == [f"cross:{o['item_key']}:{o['direction'].replace(' -> ', '>')}" for o in cx]
        for r, o in zip(rows, cx):
            frm, to = o["direction"].split(" -> ")
            assert (r["at"], r["to"], r["b"], r["u"], r["c"], r["s"], r["p"], r["ct"]) == (
                frm, to, o["buy_below"], o["units"], o["cost"], o["sell_unit"], o["profit"], o["cut_total"])
            assert r["r"] == round(o["roi"], 4) and r["cf"] == trust_of(o)["cf"] and r["fl"] == trust_of(o)["fl"]
            assert r["cm"] <= o["buy_below"]

    vf = api(world, "/api/vendor-flips", market=HORDE)
    assert [r["id"] for r in h["tovendor"]["rows"]] == [f"vendor:{o['item_id']}" for o in vf["ah_to_vendor"]]
    for r, o in zip(h["tovendor"]["rows"], vf["ah_to_vendor"]):
        assert (r["u"], r["ch"], r["b"], r["vs"], r["c"], r["p"]) == (
            o["units"], o["cheapest"], o["max_unit"], o["vendor_sell"], o["cost"], o["profit"])
        assert r["cf"] == trust_of(o)["cf"]
    va = vf["vendor_to_ah"][:deals.LIMITS["fromvendor"]]
    assert [r["id"] for r in h["fromvendor"]["rows"]] == [f"vendor_ah:{o['item_id']}" for o in va]
    for r, o in zip(h["fromvendor"]["rows"], va):
        assert (r["vp"], r["s"], r["pu"], r["pd"], r["su"], r["sd"]) == (
            o["vendor_price"], o["ah_value"], o["profit_per_unit"], o["profit_per_day"], o["suggest_units"], o["sold_per_day"])
        # these rows keep a readable basis ("sold price (7d median)"); the trust basis is quote_basis
        assert r["fl"] == trust_of(o, "quote_basis")["fl"] and not r["fl"].startswith("X")


def test_cap_per_house_and_the_total(world, monkeypatch):
    monkeypatch.setitem(deals.LIMITS, "fromvendor", 2)
    sec, _ = section(world)
    va = sec["houses"]["horde"]["fromvendor"]
    full = api(world, "/api/vendor-flips", market=HORDE)["vendor_to_ah"]
    assert len(full) > 2 and len(va["rows"]) == 2 and va["total"] == len(full)
    assert "total" not in sec["houses"]["horde"]["tovendor"]                 # not cut: no total


def _full(name_len):
    """Every list full at three houses, every optional field set, money in the millions of gold."""
    n = "X" * name_len
    big = {"b": 1234567, "u": 200, "c": 98765432, "s": 2345678, "ct": 123456, "p": 3456789, "im": 12345, "dp": 1234,
           "r": 0.1234, "cf": 55, "ag": 1234, "fl": "Mt2p", "vd": "?"}
    rows = {"flips": {"id": "flip:123456", "item": 123456, "n": n, **big, "ds": 12.3, "rk": "m", "lq": "medium", "pv": 1},
            "cross": {"id": "cross:123456:neutral>alliance", "item": 123456, "n": n, "at": "neutral", "to": "alliance", **big,
                      "dm": "m", "dd": 12.3, "rk": "m", "th": 1, "cm": 1234567},
            "tovendor": {"id": "vendor:123456", "item": 123456, "n": n, "u": 200, "ch": 1234, "b": 1234, "vs": 12345,
                         "c": 123456, "p": 123456, "r": 1.234, "cf": 55, "ag": 1234, "fl": "Mt2p", "vd": "?"},
            "fromvendor": {"id": "vendor_ah:123456", "item": 123456, "n": n, "vp": 12345, "s": 23456, "pu": 1234,
                           "sd": 12.3, "pd": 12345, "su": 123, "sy": 12.3, "w": 1, "r": 1.234, "cf": 55, "ag": 1234, "fl": "Mt2p", "vd": "?"}}
    house = {k: {"rows": [dict(rows[k]) for _ in range(lim)], "total": 999} for k, lim in deals.LIMITS.items()}
    sec = {"v": 1, "t": 1795600000, "houses": {k: house for k in ("horde", "alliance", "neutral")}, "st": "balanced"}
    return len(datafile.to_lua(sec, 1).encode())


def test_size_budget_with_full_lists():
    """The caps keep the section inside its 48 KB budget at the worst: three houses, every list full,
    40-letter names and every field set (about 42 KB)."""
    assert _full(40) < deals.BUDGET, _full(40)


def test_a_failing_list_costs_only_that_list(world, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("flips broke")
    monkeypatch.setattr(Services, "flips", boom)
    sec, _ = section(world)
    h = sec["houses"]["horde"]
    assert h["flips"] == {"rows": [], "err": 1} and h["cross"]["rows"] and h["tovendor"]["rows"]


def test_no_houses_no_section():
    ext, rep = H.ingame.build_sections(None, H.NOW_MS, {}, H.core_file(), [("deals", deals)], strict=True)
    assert "deals" not in ext and not rep.errors


def test_cross_cart_limit_follows_the_dashboards_cart_button():
    """app.js cartButton: the dearest listing the plan buys, +5%, never above the break-even."""
    o = {"tiers": [[120, 3], [100, 2], [200, 10]]}
    assert deals.cross_cart_max(o, 4, 1000) == math.ceil(120 * 1.05) == 126      # 2 at 1c00 + 2 of the 3 at 1c20
    assert deals.cross_cart_max(o, 2, 1000) == 105
    assert deals.cross_cart_max(o, 50, 150) == 150                                 # capped at the break-even
    assert deals.cross_cart_max({}, 3, 300) == 300


# ── in the game (mock client) ──────────────────────────────────────────────
VIEW = r"""
local function view(ns, key)
  ns.shell.settings().dealsView = key
  ns.shell.refresh()
  local pg = ns.shell.page("TabDeals")
  local out = { header = ns.tabs.snapshot("TabDeals").header, bar = ns.tabs.snapshot("TabDeals").bar }
  for i, tb in ipairs(pg.tables) do
    if tb:IsShown() then
      out.index, out.snap = i, tb:Snapshot()
      out.data = {}
      for j, d in ipairs(tb.view) do out.data[j] = { id = d.id, b = d.b, p = d.p, u = d.u, cm = d.cm, pd = d.pd } end
    end
  end
  return out
end
"""


@needs_lua
def test_the_tab_renders_every_list_with_the_apps_numbers(world, tmp_path):
    p = H.write_file(tmp_path, [("deals", deals)], svc=services(world), now_ms=world[1], houses=HOUSES)
    sec = datafile_section(p)
    script = VIEW + """return function(ns, snap)
      return { flips = view(ns, "flips"), cross = view(ns, "cross"), tovendor = view(ns, "tovendor"), fromvendor = view(ns, "fromvendor") }
    end"""
    snap = H.render_tab(p, "TabDeals", now=world[1] // 1000, script=script)
    assert snap["state"] == "ok" and not snap["errors"], snap
    nav = snap["nav"]
    assert "TabDeals" in nav and nav.index("TabDeals") < nav.index("More")
    s = snap["script"]
    for i, key in enumerate(("flips", "cross", "tovendor", "fromvendor"), 1):
        v = s[key]
        assert v["index"] == i, key                       # the chosen list is the one shown
        rows = sec["houses"]["horde"][key]["rows"]
        # the same rows, ids and numbers as the file (and so the API), in the default order
        sort = "pd" if key == "fromvendor" else "p"
        want = sorted(rows, key=lambda r: -r[sort])
        assert [d["id"] for d in v["data"]] == [r["id"] for r in want], key
        assert [(d.get("b"), d.get("p"), d.get("pd")) for d in v["data"]] == [(r.get("b"), r.get("p"), r.get("pd")) for r in want]
        assert "Horde" in v["header"] and "just now" in v["header"]
    f = s["flips"]["snap"]
    assert f["header"] == ["Item", "Buy <=", "Units", "Profit", "ROI", "Trust"] and f["actions"] == ["Cart", "Search"]
    top = sec["houses"]["horde"]["flips"]["rows"][0]
    row = f["rows"][0]
    assert row[0] == top["n"] and plain(row[1]) == money(top["b"]) and row[2] == str(top["u"])
    assert plain(row[3]) == money(top["p"]) and row[4] == f"{math.floor(top['r'] * 100 + 0.5)}%"
    word, rest = plain(row[5]).split(" ", 1)          # the dashboard's word, then the figure: "High 74% · live now"
    assert word in ("High", "Medium", "Low", "Stale") and rest.startswith(f"{top['cf']}%")
    c = s["cross"]["snap"]
    assert c["header"][1] == "Route" and c["rows"][0][1] == "N > H"
    assert s["fromvendor"]["snap"]["actions"] == ["App"]                    # bought from a vendor: no AH action


def datafile_section(p):
    """The section as the game reads it (the written Lua file, parsed by the mock client)."""
    script = r"""return function(ns, snap)
      local function copy(v) if type(v) ~= "table" then return v end; local o = {}; for k, x in pairs(v) do o[k] = copy(x) end; return o end
      return copy(GoldIntelData.ext.deals)
    end"""
    return H.render_tab(p, "TabDeals", script=script)["script"]


@needs_lua
def test_top_n_of_m_in_the_header(world, tmp_path, monkeypatch):
    monkeypatch.setitem(deals.LIMITS, "fromvendor", 2)
    p = H.write_file(tmp_path, [("deals", deals)], svc=services(world), now_ms=world[1], houses=HOUSES)
    n = len(api(world, "/api/vendor-flips", market=HORDE)["vendor_to_ah"])
    snap = H.render_tab(p, "TabDeals", now=world[1] // 1000, script=VIEW + 'return function(ns) return view(ns, "fromvendor") end')
    assert f"top 2 of {n}" in snap["script"]["header"], snap["script"]["header"]


@needs_lua
def test_search_is_one_press_one_request_and_cart_none(world, tmp_path):
    p = H.write_file(tmp_path, [("deals", deals)], svc=services(world), now_ms=world[1], houses=HOUSES)
    script = VIEW + r"""return function(ns, snap)
      local out = {}
      view(ns, "flips")
      local tb = ns.shell.page("TabDeals").tables[1]
      local line = tb.lines[1]
      local n0 = #MOCK.calls
      line.buttons[2]:Click()                              -- Search: kind ah, one request
      out.search = #MOCK.calls - n0
      out.last = MOCK.calls[#MOCK.calls]
      out.target = ns.ah.target and { id = ns.ah.target.id, max = ns.ah.target.max, want = ns.ah.target.want }
      n0 = #MOCK.calls
      line.buttons[1]:Click()                              -- Cart: not a press, no request
      line:GetScript("OnClick")(line, "LeftButton")        -- row click: opens the app link, no request
      out.cartCalls = #MOCK.calls - n0
      out.cart = GoldIntelDB.cartAdd and GoldIntelDB.cartAdd[1]
      -- the Neutral -> Horde row bought at the Neutral house, while you stand at the Horde AH
      view(ns, "cross")
      tb = ns.shell.page("TabDeals").tables[2]
      line = tb.lines[1]
      out.crossSearchEnabled = line.buttons[2].enabled
      n0 = #MOCK.calls
      line.buttons[2]:Click()
      out.crossSearch = #MOCK.calls - n0
      line.buttons[1]:Click()
      for _, c in ipairs(GoldIntelDB.cartAdd) do if c.g == "cross" then out.crossCart = c end end
      out.bar = ns.tabs.snapshot("TabDeals").bar
      return out
    end"""
    snap = H.render_tab(p, "TabDeals", now=world[1] // 1000, ah_open=True, script=script)
    s = snap["script"]
    sec = section(world)[0]["houses"]
    top = max(sec["horde"]["flips"]["rows"], key=lambda r: r["p"])
    assert s["search"] == 1 and s["last"] == f"SendSearchQuery {top['item']}", s
    assert s["target"] == {"id": top["item"], "max": top["b"], "want": top["u"]}
    assert s["cartCalls"] == 0
    assert s["cart"]["id"] == top["item"] and s["cart"]["q"] == top["u"] and s["cart"]["max"] == top["b"]
    assert s["cart"]["at"] == "horde" and s["cart"]["g"] == "flip"
    cx = max(sec["horde"]["cross"]["rows"], key=lambda r: r["p"])
    assert cx["at"] == "neutral"
    assert s["crossSearchEnabled"] is False and s["crossSearch"] == 0          # not at the house you buy at
    assert s["crossCart"]["at"] == "neutral" and s["crossCart"]["to"] == "horde" and s["crossCart"]["max"] == cx["cm"]
    assert s["crossCart"]["q"] == cx["u"]


@needs_lua
def test_buy_is_handed_to_the_existing_one_press_buy(world, tmp_path):
    """After Search finds listings under the row's limit, the action bar is the shared Buy (ns.buyNext)."""
    p = H.write_file(tmp_path, [("deals", deals)], svc=services(world), now_ms=world[1], houses=HOUSES)
    script = VIEW + r"""return function(ns, snap)
      view(ns, "flips")
      local tb = ns.shell.page("TabDeals").tables[1]
      tb.lines[1].buttons[2]:Click()
      local before = ns.tabs.snapshot("TabDeals").bar.main
      local real = ns.buyPlan
      ns.buyPlan = function() return { kind = "commodity", id = tb.lines[1].data.item, qty = 1, cost = 1, unit = 1 } end
      ns.shell.refresh()
      local after = ns.tabs.snapshot("TabDeals").bar.main
      local called = 0
      local realNext = ns.buyNext
      ns.buyNext = function() called = called + 1 end
      ns.shell.refresh()
      _G.GoldIntelFrame.bar.main:Click()
      ns.buyPlan, ns.buyNext = real, realNext
      return { before = before, after = after, called = called }
    end"""
    s = H.render_tab(p, "TabDeals", now=world[1] // 1000, ah_open=True, script=script)["script"]
    assert s["before"] == "Save now" and s["after"] == "Buy" and s["called"] == 1, s


@needs_lua
def test_ages_count_from_the_sections_build_after_a_quick_write(world, tmp_path):
    """The quick write moves GoldIntelData.t; the tab's rows stay dated by the section's t."""
    p = H.write_file(tmp_path, [("deals", deals)], svc=services(world), now_ms=world[1], houses=HOUSES)
    text = p.read_text().replace(f"t={world[1] // 1000},", f"t={world[1] // 1000 + 7200},", 1)   # the file's t, 2 h on
    p.write_text(text)
    script = VIEW + r"""return function(ns, snap)
      local v = view(ns, "cross")
      local pg = ns.shell.page("TabDeals")
      local t = ns.tabs.rowTrust(pg.tables[2].view[1], pg.sec)
      return { age = t.age, file = GoldIntelData.t, sec = pg.sec.t, header = v.header }
    end"""
    s = H.render_tab(p, "TabDeals", now=world[1] // 1000 + 7200, script=script)["script"]
    row = max(section(world)[0]["houses"]["horde"]["cross"]["rows"], key=lambda r: r["p"])
    assert s["file"] - s["sec"] == 7200
    assert s["age"] == row["ag"] * 60 + 7200 + 10, s                  # + the harness's 10 s of login
    assert "2 h old" in s["header"]


def test_core_deal_rows_carry_their_observation_time(world):
    """The core lists (Buy page deals, Neutral/Faction flips) get `ob`: a quick write can't make them look younger."""
    svc = services(world)
    d = datafile.build(svc, world[1])
    h = d["markets"]["horde"]
    assert h["deals"] and h["cross"]
    fl = {f"{o['item_key']}": o for o in svc.flips(HORDE)["opportunities"]}
    for r in h["deals"]:
        o = fl[str(r["id"])]
        assert r["ob"] == world[1] // 1000 - o["age"] and r["ag"] == o["age"] // 60
    assert all("ob" in r for r in h["cross"])


# ── against a realistic database (opt-in: GI_DEALS_DB=<a copy>) ─────────────
@pytest.mark.skipif(not os.environ.get("GI_DEALS_DB"), reason="set GI_DEALS_DB to a COPY of a realistic database")
def test_parity_on_a_realistic_database():
    """GI_DEALS_DB: a copy of e.g. /tmp/dv2.db. GI_DEALS_NOW: the clock (ms; default: its newest scan + 30 min).
    GI_DEALS_HOUSES: kind=market,... (default: the busiest market of each faction)."""
    path = os.environ["GI_DEALS_DB"]
    repo = SQLiteRepository(path)
    now = int(os.environ.get("GI_DEALS_NOW") or (repo.one("SELECT MAX(observed_at) t FROM ingest_batch")["t"] + 1_800_000))
    if os.environ.get("GI_DEALS_HOUSES"):
        houses = dict(x.split("=") for x in os.environ["GI_DEALS_HOUSES"].split(","))
    else:
        houses = {}
        for r in repo.query("""SELECT m.faction f, m.market_id id, COUNT(*) n FROM price_daily p JOIN market m USING (market_id)
                               GROUP BY m.market_id ORDER BY n DESC"""):
            if r["f"] in ("horde", "alliance", "neutral"):
                houses.setdefault(r["f"], r["id"])
    repo.close()
    world = (path, now)
    svc = Services(SQLiteRepository(path), clock=lambda: now)
    data = H.build_data([("deals", deals)], svc=svc, now_ms=now, houses=houses)
    sec = data["ext"]["deals"]
    assert len(datafile.to_lua(sec, 1).encode()) < deals.BUDGET
    compared = 0
    for kind, m in houses.items():
        h = sec["houses"][kind]
        fl = [o for o in api(world, "/api/flips", market=m, strategy="balanced")["opportunities"] if not o.get("demoted")]
        assert [r["id"] for r in h["flips"]["rows"]] == [f"flip:{o['item_key']}" for o in fl][:deals.LIMITS["flips"]]
        for r, o in zip(h["flips"]["rows"], fl):
            assert (r["b"], r["p"], r["u"]) == (o["buy_below"], o["expected_net_profit"], o["units_available"])
            compared += 1
        cx = api(world, "/api/cross-ah", market=m, min_roi="0.15")["opportunities"]
        for r, o in zip(h["cross"]["rows"], cx):
            assert (r["b"], r["p"], r["u"]) == (o["buy_below"], o["profit"], o["units"])
            compared += 1
        vf = api(world, "/api/vendor-flips", market=m)
        for r, o in zip(h["tovendor"]["rows"], vf["ah_to_vendor"]):
            assert (r["b"], r["p"], r["u"], r["cf"]) == (o["max_unit"], o["profit"], o["units"], TX.row_fields(o)["cf"])
            compared += 1
        for r, o in zip(h["fromvendor"]["rows"], vf["vendor_to_ah"]):
            assert (r["vp"], r["pd"]) == (o["vendor_price"], o["profit_per_day"])
            compared += 1
        assert h["tovendor"].get("total", len(h["tovendor"]["rows"])) == len(vf["ah_to_vendor"])
    print(f"realistic parity: {compared} rows compared over {houses}")
