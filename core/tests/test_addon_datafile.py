"""GoldIntelData.lua: built from the database, valid Lua, written next to the addon, kept on updates."""
import importlib.util
import sys
from pathlib import Path

import pytest

from goldintel.companion import datafile
from goldintel.db.repository import SQLiteRepository

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import luarun  # noqa: E402


def test_lua_rendering_escapes_and_keys():
    s = datafile.render({"a": 'x"y\\z\nq', 5: [1, None, True], "bad key": 1.5})
    assert '\\"' in s and "\\\\" in s and "\\010" in s and "[5]={1,nil,true}" in s and '["bad key"]=1.5' in s
    if luarun.find_lib():
        L = luarun.Lua()
        assert L.run((s + 'assert(GoldIntelData.a == "x\\"y\\\\z\\nq")').encode(), "t") is None


def test_addon_dir_from_saved_variables_path(tmp_path):
    sv = tmp_path / "_forever_" / "WTF" / "Account" / "ACC" / "SavedVariables" / "GoldIntel.lua"
    sv.parent.mkdir(parents=True)
    assert datafile.addon_dir(str(sv)) is None                        # addon not installed
    (tmp_path / "_forever_" / "Interface" / "AddOns" / "GoldIntel").mkdir(parents=True)
    assert datafile.addon_dir(str(sv)).name == "GoldIntel"


@pytest.fixture
def market_db(tmp_path):
    sys.path.insert(0, str(Path(__file__).parent))
    from test_cross_ah import build
    from goldintel.db.repository import now_ms
    svc = build(now_ms())      # recent scans: the data-file worker reads the real clock
    return svc


def test_build_has_items_lists_and_loads_in_lua(market_db):
    svc = market_db
    svc.repo.set_setting("shopping.list", [{"rid": 1, "n": 2}])
    d = datafile.build(svc)
    assert {"horde", "neutral"} <= set(d["markets"])
    h = d["markets"]["horde"]
    assert h["items"] and all(isinstance(k, int) for k in h["items"])
    mv, mn, dpd, med, sig = next(iter(h["items"].values())).split(",")[:5]     # + trust fields (vm 1)
    assert mv.isdigit() and sig in ("", "B", "S", "K", "A", "H")
    assert h["cross"] and {"id", "n", "from", "b", "s", "u", "p"} <= set(h["cross"][0])
    if luarun.find_lib():
        L = luarun.Lua()
        assert L.run((datafile.render(d) + "assert(type(GoldIntelData.markets.horde.items) == 'table')").encode(), "d") is None


def test_no_empty_top_level_recipes(market_db):
    """GB-163 / INT-901: the top-level `recipes` was always {} (recipes are per market, m.recipes, which is
    all the addon reads). It is no longer written; the addon's own tests run on data files without it
    (e.g. tools/addon_test/test_usual_price.lua), and Data.lua's sanitizer treats it as optional."""
    d = datafile.build(market_db)
    assert "recipes" not in d
    assert all("recipes" in m for m in d["markets"].values())
    data_lua = (ROOT / "addon" / "GoldIntel" / "Data.lua").read_text(encoding="utf-8")
    assert "GoldIntelData.recipes" not in data_lua and "data.recipes" not in data_lua
    if luarun.find_lib():
        L = luarun.Lua()
        assert L.run((datafile.render(d) + "assert(GoldIntelData.recipes == nil)").encode(), "d") is None


def test_worker_writes_file_and_skips_when_unchanged(tmp_path, market_db):
    import shutil
    db = tmp_path / "w.db"
    market_db.repo.conn.commit()
    market_db.repo.conn.execute(f"VACUUM INTO '{db}'")
    sv = tmp_path / "_forever_" / "WTF" / "Account" / "A" / "SavedVariables" / "GoldIntel.lua"
    sv.parent.mkdir(parents=True)
    addon = tmp_path / "_forever_" / "Interface" / "AddOns" / "GoldIntel"
    addon.mkdir(parents=True)
    w = datafile.DataFileWorker(str(db), lambda: str(sv), min_gap_s=0)
    st = w.run_once()
    assert st["state"] == "ok" and (addon / "GoldIntelData.lua").read_text().startswith("-- Written by the Gold Intel app")
    assert w.run_once()["state"] == "unchanged"
    shutil.rmtree(addon)
    assert datafile.DataFileWorker(str(db), lambda: str(sv)).run_once()["state"] == "no_addon"


def test_windows_addon_update_keeps_the_data_file(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    spec = importlib.util.spec_from_file_location("gw2", ROOT / "windows" / "goldintel_win.py")
    win = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(win)
    wow = tmp_path / "_forever_"
    dst = wow / "Interface" / "AddOns" / "GoldIntel"
    dst.mkdir(parents=True)
    (dst / "GoldIntel.toc").write_text("## Version: 0.0.1\n")
    (dst / "GoldIntelData.lua").write_text("GoldIntelData = {v=1}\n")
    assert win.sync_addon(wow, lambda q, yes_no=False: True) == "updated"
    assert (dst / "GoldIntelData.lua").read_text() == "GoldIntelData = {v=1}\n"


def test_drop_data_for_tooltips():
    from goldintel.companion.datafile import drop_data, to_lua
    from goldintel.db.repository import SQLiteRepository
    repo = SQLiteRepository()
    cols = "(npc_id, object_id, item_id, drop_rate, avg_quantity, sample_size, source)"
    rows = [(1036, None, 2589, 0.5, 1.5, 42, "addon:your-loot"), (1036, None, 2589, 0.3, None, 8, "everloot"),
            (1036, None, 4306, 0.1, None, 30, "everloot"), (1036, None, 999, 0.9, 1, 3, "addon:your-loot"),
            (None, 1731, 2770, 1.0, 2.2, 15, "addon:your-loot")]
    for r in rows:
        try:
            repo.conn.execute(f"INSERT INTO loot_table_entry {cols} VALUES (?,?,?,?,?,?,?)", r)
        except Exception:
            pass
    d = drop_data(repo)
    assert d["n"][1036] == "42|2589:0.5:1.5;4306:0.1:0"        # best-sampled per item; low samples left out
    assert d["o"][1731] == "15|2770:1.0:2.2"
    assert "[1036]=" in to_lua(d)


@pytest.mark.perf  # wall-clock bound (GB-185)
def test_cart_send_patches_the_last_build_quickly(tmp_path, market_db):
    """Sending the cart reuses the last full build (prices) and only rewrites your own state."""
    import time as _t
    db = tmp_path / "q.db"
    market_db.repo.conn.commit()
    market_db.repo.conn.execute(f"VACUUM INTO '{db}'")
    sv = tmp_path / "_forever_" / "WTF" / "Account" / "A" / "SavedVariables" / "GoldIntel.lua"
    sv.parent.mkdir(parents=True)
    addon = tmp_path / "_forever_" / "Interface" / "AddOns" / "GoldIntel"
    addon.mkdir(parents=True)
    w = datafile.DataFileWorker(str(db), lambda: str(sv), min_gap_s=0)
    assert w.quick_once()["state"] == "no_cache"                    # nothing built yet: needs a full build
    assert w.run_once(force=True)["state"] == "ok" and datafile.cache_path(str(db)).exists()
    before = (addon / "GoldIntelData.lua").read_text()
    assert "cart=" not in before
    repo = SQLiteRepository(str(db))
    repo.set_setting("cart", [{"k": "c1", "id": 2589, "q": 20, "max": 150, "from": "horde", "to": "", "sell": 0,
                               "group": "craft", "why": "test"}])
    repo.commit()
    repo.close()
    t0 = _t.monotonic()
    st = w.quick_once()
    assert st["state"] == "ok" and st["where"] == "quick" and _t.monotonic() - t0 < 5
    after = (addon / "GoldIntelData.lua").read_text()
    assert "cart=" in after
    assert 'items={["' not in after and "items={[" in after        # numeric keys survive the cache (JSON)
    # the price part is the same build
    import re as _re
    strip = lambda t: _re.sub(r"\n(cart|t)=.*", "", t)
    assert strip(before).count("items=") == strip(after).count("items=")
    if luarun.find_lib():
        L = luarun.Lua()
        assert L.run((after + "assert(GoldIntelData.cart[1].id == 2589 and GoldIntelData.cart[1].q == 20)").encode(), "c") is None


def test_concurrent_writers_never_swap_in_a_torn_file(tmp_path):
    """GI-064: every writer has a temp file of its own (they shared `<name>.tmp`)."""
    import threading
    from goldintel.companion import datafile as DF
    out = tmp_path / "GoldIntelData.lua"
    bodies = [{"v": 2, "t": i, "markets": {"horde": {"items": {j: "x" * 200 for j in range(300)}}}} for i in range(8)]
    renders = {DF.render(b) for b in bodies}
    errs = []

    def w(b):
        try:
            for _ in range(5):
                DF.write(out, b)
                DF.save_cache(str(tmp_path / "g.db"), b)
        except Exception as e:  # pragma: no cover - the test reports it
            errs.append(e)
    ts = [threading.Thread(target=w, args=(b,)) for b in bodies]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errs and out.read_text() in renders
    assert not [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")]
    import json
    assert json.loads(DF.cache_path(str(tmp_path / "g.db")).read_text())["v"] == 2


def test_variant_prices_reach_the_game(tmp_path):
    """GI-033 remainder: random-suffix variants' own prices go to the in-game file (by suffix id)."""
    import json as _j
    from goldintel.ingest.service import IngestService
    from goldintel.markets import canonical_market
    from goldintel.market.history import DAY_MS
    NOW = 1_795_000_000_000
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    ing = IngestService(repo, clock=lambda: NOW)
    for d, price in ((2, 5000), (1, 7000), (0, 6000)):
        obs = [{"item_id": 9000004, "variant": "sfx:1203", "quantity": 1, "unit_buyout": price, "auction_ref": f"v{d}"},
               {"item_id": 9000004, "quantity": 1, "unit_buyout": 900, "auction_ref": f"b{d}"},
               {"item_id": 9000004, "variant": "bz:1;", "quantity": 1, "unit_buyout": 1, "auction_ref": f"z{d}"}]
        ing.import_bytes("addon", _j.dumps({"observed_at": NOW - d * DAY_MS - 3_600_000, "complete": True,
                                            "observations": obs}).encode(), parser="json", market_id="forever.us.pvp.horde")
    from goldintel.services import Services
    svc = Services(repo, clock=lambda: NOW)
    svc.refresh_rollups(NOW - 5 * DAY_MS)
    today = NOW // DAY_MS
    v = datafile.variant_prices(repo, "forever.us.pvp.horde", today)
    assert list(v) == [9000004] and list(v[9000004]) == [1203]           # only suffix variants (bz: can't be matched)
    mv, med, days, age = v[9000004][1203].split(",")
    assert (int(mv), int(med), int(days), int(age)) == (6000, 6000, 3, 0)  # newest 6000; median of 5000/7000/6000
    d = datafile.build(svc, now=NOW)
    assert d["markets"]["horde"]["vars"][9000004][1203] == v[9000004][1203]
    lua = datafile.render(d)
    assert "vars=" in lua and "[1203]=" in lua


def test_data_file_writer_never_writes_an_unloadable_file():
    """GB-080 (INT-014 + SEC-011, nonfinite.py / lua_roundtrip.py): inf/-inf/nan, a bool key and a lone
    surrogate went into GoldIntelData.lua as `inf`, `-inf` (the whole file failed to load), `[True]`, or
    raised on write. The real Lua must load the file and read the other values."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
    import luarun
    from goldintel.companion.datafile import render
    data = {"v": 2, "t": 1, "markets": {}, "ext": {"v": 1, "deals": {"v": 1, "a": float("-inf"), "b": float("inf"),
            "c": float("nan"), "ok": 7, "flags": {True: 1, False: 2}, "name": "Bad\ud800Name"}}}
    text = render(data)
    text.encode("utf-8")
    if luarun.find_lib() is None:
        return
    lua = luarun.Lua()
    try:
        err = lua.run((text + "\nassert(GoldIntelData.ext.deals.ok == 7)\nassert(GoldIntelData.ext.deals.a == nil)\n"
                       "assert(GoldIntelData.ext.deals.flags[true] == 1 and GoldIntelData.ext.deals.flags[false] == 2)\n").encode(),
                      "GoldIntelData.lua")
    finally:
        lua.close()
    assert err is None, err


def test_wrong_typed_top_level_fields_are_left_out_before_writing(tmp_path):
    """GB-148 app side: the addon validates only v and markets, so the writer guarantees the rest."""
    from goldintel.companion.datafile import check_shape, write
    data = {"v": 2, "t": 1, "markets": {"horde": {"id": "x"}, "alliance": "oops"}, "cart": [
        {"k": "a", "id": 1, "q": 2, "max": 3}, {"k": "b", "id": "1", "q": 2, "max": 3}], "fees": [1], "app": "http://x"}
    bad = check_shape(dict(data))
    assert "fees" in bad and "markets.alliance" in bad and any(b.startswith("cart") for b in bad)
    write(tmp_path / "GoldIntelData.lua", data)
    text = (tmp_path / "GoldIntelData.lua").read_text()
    assert "fees" not in text and "oops" not in text and '"a"' in text and '"b"' not in text
