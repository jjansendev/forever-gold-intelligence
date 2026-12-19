"""In-game sections (companion/ingame; GI-098, P4-08) and the tab harness (P5-01; docs/INGAME_TABS.md)."""
import json
import re
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ingame_demo_section as demo  # noqa: E402
import ingame_harness as H  # noqa: E402

from goldintel.companion import datafile, ingame  # noqa: E402
from goldintel.companion.ingame import ExtensionError  # noqa: E402

needs_lua = pytest.mark.skipif(not H.luarun.find_lib(), reason="liblua 5.4 not installed")


def mod(name="m", **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    return m


def sections(modules, strict=False, data=None):
    data = data or H.core_file()
    houses = {k: mk["id"] for k, mk in data["markets"].items()}
    return ingame.build_sections(None, H.NOW_MS, houses, data, modules, strict=strict)


# ── namespacing and contract errors (Python side) ─────────────────────────
def test_section_is_namespaced_versioned_and_timed():
    ext, rep = sections([("demo", demo)], strict=True)
    assert ext["v"] == 1 and set(ext) == {"v", "demo"}
    s = ext["demo"]
    assert s["v"] == 1 and s["t"] == H.NOW_MS // 1000
    h = s["houses"]["horde"]
    assert len(h["rows"]) == 3 and h["total"] == 5                       # capped, with the total
    r = h["rows"][0]
    assert {"id", "item", "cf", "fl", "ag"} <= set(r) and r["cf"] == 20 and r["ag"] == 10   # trust fields
    assert rep.sections["demo"]["ok"] and 0 < rep.sections["demo"]["bytes"] < demo.BUDGET


def test_core_key_overwrite_is_refused():
    def evil(ctx):
        ctx.data["items"] = {}                                           # top-level core key
        return {"rows": []}

    def evil_nested(ctx):
        ctx.data["markets"]["horde"]["items"] = {"x": 1}                 # nested core key
        return {"rows": []}

    data = H.core_file()
    data["items"] = {"keep": 1}
    for fn in (evil, evil_nested):
        with pytest.raises(TypeError):
            sections([("evil", mod(VERSION=1, build=fn))], strict=True, data=data)
        ext, rep = sections([("evil", mod(VERSION=1, build=fn))], data=data)
        assert ext["evil"]["err"] == "build failed" and not rep.sections["evil"]["ok"]
    assert data["items"] == {"keep": 1} and data["markets"]["horde"]["items"] == {}
    # a module can still read the file built so far
    seen = {}
    sections([("r", mod(VERSION=1, build=lambda ctx: seen.update(n=len(ctx.data["markets"]["horde"]["deals"]),
                                                                 k=sorted(ctx.data["markets"]))))], strict=True)
    assert seen == {"n": 0, "k": ["alliance", "horde", "neutral"]}


def test_duplicate_and_bad_names_and_legacy_hooks_are_errors():
    a = mod(NAME="same", VERSION=1, build=lambda ctx: {"rows": [1]})
    b = mod(NAME="same", VERSION=1, build=lambda ctx: {"rows": [2]})
    with pytest.raises(ExtensionError, match="duplicate"):
        sections([("a", a), ("b", b)], strict=True)
    ext, rep = sections([("a", a), ("b", b)])
    assert ext["same"]["rows"] == [1] and any("duplicate" in e for e in rep.errors)      # the first wins, loudly
    for bad, why in ((mod(NAME="Bad-Name", VERSION=1, build=lambda c: {}), "NAME"),
                     (mod(NAME="v", VERSION=1, build=lambda c: {}), "duplicate"),           # ext.v is the framework's
                     (mod(VERSION=0, build=lambda c: {}), "VERSION"),
                     (mod(VERSION="1", build=lambda c: {}), "VERSION"),
                     (mod(VERSION=1, market_section=lambda *a: None), "no longer supported"),
                     (mod(VERSION=1), "no build")):
        with pytest.raises(ExtensionError, match=why):
            sections([("x", bad)], strict=True)
        ext, rep = sections([("x", bad)])
        assert set(ext) <= {"v"} and rep.errors


def test_framework_keys_and_non_dict_payloads_are_refused():
    for payload in ({"v": 9, "rows": []}, {"t": 1}, {"err": "x"}, [1, 2]):
        with pytest.raises(ExtensionError):
            sections([("p", mod(VERSION=1, build=lambda ctx, p=payload: p))], strict=True)
        ext, _ = sections([("p", mod(VERSION=1, build=lambda ctx, p=payload: p))])
        assert ext["p"]["err"] == "build failed" and ext["p"]["v"] == 1
    ext, rep = sections([("p", mod(VERSION=1, build=lambda ctx: None))], strict=True)
    assert "p" not in ext and "p" not in rep.sections                    # None: no section this time


def test_size_budget_warns_then_refuses():
    rows = [{"id": i, "n": "x" * 40} for i in range(40)]                 # ~2.5 KB rendered
    size = ingame._size({"v": 1, "t": H.NOW_MS // 1000, "rows": rows})
    ok = mod(VERSION=1, BUDGET=size + 10, build=lambda ctx: {"rows": rows})
    warn = mod(VERSION=1, BUDGET=size - 10, build=lambda ctx: {"rows": rows})
    refuse = mod(VERSION=1, BUDGET=size // 2 - 10, build=lambda ctx: {"rows": rows})
    ext, rep = sections([("ok", ok), ("warn", warn), ("refuse", refuse)])
    assert "warn" not in ext["ok"] and rep.sections["ok"]["bytes"] == size
    assert ext["warn"]["warn"] == "over budget" and len(ext["warn"]["rows"]) == 40     # kept, flagged
    assert ext["refuse"] == {"v": 1, "t": H.NOW_MS // 1000, "err": "too large"}       # the tab says so
    with pytest.raises(ExtensionError, match="budget"):
        sections([("refuse", refuse)], strict=True)
    # the measure is the bytes the game parses: datafile.to_lua of the section
    assert size == len(datafile.to_lua(ext["ok"], 1).encode())


def test_one_failing_section_costs_only_itself():
    boom = mod(VERSION=1, build=lambda ctx: 1 / 0)
    ext, rep = sections([("boom", boom), ("demo", demo)])
    assert ext["boom"]["err"] == "build failed" and ext["demo"]["houses"]
    assert "ZeroDivisionError" in rep.sections["boom"]["err"]


def test_discovery_falls_back_to_the_known_list(monkeypatch):
    """A frozen build may list no modules through pkgutil: the KNOWN names are imported directly."""
    import importlib.util
    import pkgutil
    fake = mod("goldintel.companion.ingame.intel", VERSION=1, build=lambda ctx: {"rows": []})
    monkeypatch.setitem(sys.modules, "goldintel.companion.ingame.intel", fake)
    monkeypatch.setattr(pkgutil, "iter_modules", lambda path=None: iter(()))
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec",
                        lambda n, *a: object() if n == "goldintel.companion.ingame.intel" else real(n, *a))
    found = dict(ingame.discover())             # plus the shipped tab modules (deals, ...): also on KNOWN
    assert found["intel"] is fake and set(found) <= set(ingame.KNOWN)
    assert set(ingame.KNOWN) == {"auctions", "crafting", "deals", "demand", "intel"}


def test_shipped_package_has_no_sections_yet():
    """Until the tab PRs land the file's ext stays {v = 1} (test_ack_protocol relies on it too)."""
    ext, rep = ingame.build_sections(None, H.NOW_MS, {}, H.core_file())
    assert ext == {"v": datafile.EXT_VERSION} and not rep.errors


# ── through the real data file ───────────────────────────────────────────
@pytest.fixture
def market_svc():
    from test_cross_ah import build
    return build()


def test_datafile_build_writes_sections_under_ext(market_svc, monkeypatch):
    monkeypatch.setattr(ingame, "discover", lambda: [("demo", demo)])
    d = datafile.build(market_svc)
    assert set(d["ext"]) == {"v", "demo"}
    assert set(d["ext"]["demo"]["houses"]) == set(d["markets"])         # one entry per house in the file
    assert "demo" not in d and "houses" not in d                        # nothing outside ext


def test_quick_write_keeps_sections_and_their_build_time(tmp_path, market_svc, monkeypatch):
    monkeypatch.setattr(ingame, "discover", lambda: [("demo", demo)])
    db = tmp_path / "q.db"
    market_svc.repo.conn.commit()
    market_svc.repo.conn.execute(f"VACUUM INTO '{db}'")
    d = datafile.build(market_svc, H.NOW_MS)
    datafile.save_cache(str(db), d)
    out = tmp_path / "GoldIntelData.lua"
    later = H.NOW_MS + 3_600_000
    assert datafile.quick_write(str(db), out, now=later)
    cached = json.loads(datafile.cache_path(str(db)).read_text())
    assert cached["ext"]["demo"]["t"] == H.NOW_MS // 1000
    if H.luarun.find_lib():
        L = H.luarun.Lua()
        chk = (f"assert(GoldIntelData.t == {later // 1000}, 'file time is the quick write')\n"
               f"assert(GoldIntelData.ext.demo.t == {H.NOW_MS // 1000}, 'the section keeps its build time')\n"
               "assert(#GoldIntelData.ext.demo.houses.horde.rows == 3)")
        assert L.run((out.read_text() + chk).encode(), "q") is None
        L.close()


# ── the extension harness: Python export -> real Lua file -> mock client renders the tab ─
@needs_lua
def test_harness_renders_the_demo_tab(tmp_path):
    p = H.write_file(tmp_path, [("demo", demo)])
    assert p.read_text().startswith("-- Written by the Gold Intel app")
    snap = H.render_tab(p, "Demo", [H.TAB_DEMO])
    assert snap["state"] == "ok" and not snap.get("message") and not snap["errors"], snap
    nav = snap["nav"]
    assert nav.index("Demo") == nav.index("More") - 1                   # before Settings
    assert snap["header"].startswith("Data as of ") and "just now" in snap["header"] and "top 3 of 5" in snap["header"]
    t = snap["tables"][0]
    assert t["header"] == ["Item", "Profit", "Units", "Trust"] and t["actions"] == ["Cart", "Search"]
    assert [r[0] for r in t["rows"]] == ["Demo item 3", "Demo item 2", "Demo item 1"]   # default sort: profit desc
    assert plain(t["rows"][0][1]) == "30s" and t["rows"][0][2] == "3"
    # trust: 60% · live 30m (ag 30 min at build, the file is just written)
    assert "60%" in t["rows"][0][3] and "live 30m" in t["rows"][0][3]
    assert "40%" in t["rows"][1][3] and "median 20m" in t["rows"][1][3]
    assert snap["bar"]["main"] == "Save now" and snap["bar"]["status"].startswith("Demo: Data as of")


def plain(s):
    return re.sub(r"\|c[0-9a-fA-F]{8}|\|r", "", s)


@needs_lua
def test_harness_states_stale_version_error_missing(tmp_path):
    p = H.write_file(tmp_path, [("demo", demo)])
    # 13 h later: rows still shown, the stale banner and an amber header
    snap = H.render_tab(p, "Demo", [H.TAB_DEMO], now=H.NOW_MS // 1000 + 13 * 3600)
    assert snap["state"] == "ok" and snap["stale"] and "13 h old" in snap["header"] and snap["tables"][0]["rows"]
    # a section version the tab doesn't read
    v2 = mod("demo", NAME="demo", VERSION=2, build=demo.build)
    snap = H.render_tab(H.write_file(tmp_path, [("demo", v2)]), "Demo", [H.TAB_DEMO])
    assert snap["state"] == "version" and "update the addon" in snap["message"]
    # the app failed to build it
    boom = mod("demo", NAME="demo", VERSION=1, build=lambda ctx: 1 / 0)
    snap = H.render_tab(H.write_file(tmp_path, [("demo", boom)], strict=False), "Demo", [H.TAB_DEMO])
    assert snap["state"] == "error" and "couldn't build" in snap["message"]
    # an app that doesn't write it yet
    snap = H.render_tab(H.write_file(tmp_path, []), "Demo", [H.TAB_DEMO])
    assert snap["state"] == "missing" and "hasn't written" in snap["message"]


@needs_lua
def test_harness_actions_respect_one_press(tmp_path):
    p = H.write_file(tmp_path, [("demo", demo)])
    script = r"""
    return function(ns, snap)
      local tb = ns.shell.page("Demo").tables[1]
      local line = tb.lines[1]
      local before = #MOCK.calls
      line.buttons[2]:Click()                    -- Search: kind ah, its own press: one request
      local afterAh = #MOCK.calls
      line.buttons[1]:Click()                    -- Cart: not an AH action
      local cart = GoldIntelDB.cartAdd and GoldIntelDB.cartAdd[1]
      -- a non-AH action that tries an AH request is refused (it isn't a press)
      local sent = ns.ahRequest("SendSearchQuery", function() end)
      return { ah = afterAh - before, cart = cart and cart.id or false, refused = not sent,
               lastCall = MOCK.calls[#MOCK.calls] }
    end"""
    snap = H.render_tab(p, "Demo", [H.TAB_DEMO], ah_open=True, script=script)
    s = snap["script"]
    assert s["ah"] == 1 and s["lastCall"].startswith("SendSearchQuery 2591"), s     # top row: item 3 (2591)
    assert s["cart"] == 2591 and s["refused"]


@needs_lua
def test_harness_full_build_round_trip(tmp_path, market_svc):
    """The same section inside the real datafile.build output (all core keys, the real houses)."""
    p = H.write_file(tmp_path, [("demo", demo)], svc=market_svc, full=True)
    text = p.read_text()
    assert "ext={" in text and "markets={" in text
    snap = H.render_tab(p, "Demo", [H.TAB_DEMO], now=None)
    assert snap["state"] == "ok" and snap["tables"][0]["rows"], snap
