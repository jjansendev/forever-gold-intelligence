"""Item intel in game (P5-02; companion/ingame/intel.py + addon TabIntel.lua; docs/INGAME_TABS.md).

Acceptance: the same id shows the same numbers in both UIs. Every exported number is checked against the
dashboard's own answers for that item: GET /api/items/<id> (Services.item_detail) and
GET /api/items/<id>/hours (the hour-of-day card), through App.dispatch, the same code path as the browser.
Plus: what is exported (cart, watchlist, auctions, bags, top deals) and the cap, wands not disenchantable,
the budget, and the harness: the real data file rendered by the mock client (rows, the detail panel, the
"not in export" state, one AH request per Search press). All ids and prices are SYNTHETIC.

A second parity test runs on a copy of a real database when GOLDINTEL_PARITY_DB names one (never the
original: the app migrates the file it opens)."""
import json
import os
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ingame_harness as H  # noqa: E402

from goldintel.api.server import App  # noqa: E402
from goldintel.companion import datafile  # noqa: E402
from goldintel.companion.ingame import intel  # noqa: E402
from goldintel.companion.trustexport import row_fields  # noqa: E402
from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel.ingest.service import IngestService  # noqa: E402
from goldintel.market import analysis as AN  # noqa: E402
from goldintel.market import hours  # noqa: E402
from goldintel.market.history import DAY_MS  # noqa: E402
from goldintel.markets import canonical_market  # noqa: E402
from goldintel.services import Services  # noqa: E402

needs_lua = pytest.mark.skipif(not H.luarun.find_lib(), reason="liblua 5.4 not installed")

NOW = H.NOW_MS                                   # the mock client's clock: ages in game are as built
HR = 3_600_000
M = "forever.us.pvp.horde"
MAT, OUT, WAND, ARMOR, BAG, DEAL_ONLY = 9_600_001, 9_600_002, 9_600_003, 9_600_004, 9_600_005, 9_600_006
NOT_EXPORTED = 9_600_099                          # priced, but in no list: must not be in the file
TZ = ("UTC", 0)                                  # the hours' zone in this test (the app uses the computer's)


def _snap(ing, ts, prices, tag):
    obs = []
    for item, (unit, n, q) in prices.items():
        obs += [{"item_id": item, "quantity": q, "unit_buyout": unit + i, "auction_ref": f"{tag}:{item}:{i}"} for i in range(n)]
    ing.import_bytes("addon", json.dumps({"observed_at": ts, "complete": True, "observations": obs}).encode(),
                     parser="json", market_id=M, scope="all")


def _hourly(repo, item, base, cheap_hour, dear_hour, days=20, seed=3):
    """price_hourly rows (as market/hours folds them at import): cheaper at cheap_hour, dearer at dear_hour UTC."""
    r = random.Random(seed)
    rows = {}
    end = NOW // HR
    for h in range(end - days * 24, end + 1):
        d, s = divmod(h, 24)
        e = rows.setdefault(d, [[0] * 24, [0] * 24, [0] * 24])
        f = 0.9 if s == cheap_hour else 1.1 if s == dear_hour else 1.0
        e[0][s], e[1][s], e[2][s] = round(base * f * (1 + r.gauss(0, 0.005))), 50, 1
    for d, (mv, u, n) in rows.items():
        repo.conn.execute("INSERT OR REPLACE INTO price_hourly (market_id, day, item_key, mv, units, snaps) VALUES (?,?,?,?,?,?)",
                          (M, d, str(item), hours._I.pack(*mv), hours._U.pack(*u), hours._B.pack(*n)))


def build_world(db_path: str) -> Services:
    AN.invalidate()
    repo = SQLiteRepository(db_path)
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    ing = IngestService(repo, clock=lambda: NOW)
    for d in range(12, 0, -1):
        for h in (3, 15):
            f = 1 + 0.02 * (12 - d)                                  # rising 2% a day: a trend to show
            _snap(ing, NOW - d * DAY_MS - h * HR, {
                MAT: (round(500 * f), 10, 20), OUT: (3000, 6, 5), WAND: (9000, 3, 1), ARMOR: (7000, 3, 1),
                BAG: (800, 5, 10), DEAL_ONLY: (2000, 5, 5), NOT_EXPORTED: (1200, 5, 5)}, f"d{d}h{h}")
    _snap(ing, NOW - HR // 2, {MAT: (740, 10, 20), OUT: (3000, 6, 5), WAND: (9000, 3, 1), ARMOR: (7000, 3, 1),
                               BAG: (800, 5, 10), DEAL_ONLY: (2000, 5, 5), NOT_EXPORTED: (1200, 5, 5)}, "now")
    for iid, name, q, cls, sub, vend in ((MAT, "Synthetic Dust", 1, 7, 0, 100), (OUT, "Synthetic Widget", 1, 7, 0, 600),
                                         (WAND, "Synthetic Wand", 2, 2, 19, 1500), (ARMOR, "Synthetic Bracers", 2, 4, 1, 1400),
                                         (BAG, "Synthetic Ore", 1, 7, 0, 50), (DEAL_ONLY, "Synthetic Gem", 1, 7, 0, 0),
                                         (NOT_EXPORTED, "Synthetic Nothing", 1, 7, 0, 10)):
        repo.upsert_item(iid, name=name, quality=q, item_level=20, class_id=cls, subclass_id=sub, vendor_sell=vend or None,
                         source="addon", updated_at=NOW)
    # disenchanting: uncommon weapons and armour of level 15-25 give 1.5 Dust (the wand is a weapon, but Forever refuses it)
    for band, cls in (("bw", 2), ("ba", 4)):
        repo.conn.execute("INSERT INTO disenchant_band VALUES (?,?,2,15,25,'Uncommon 15-25',50,'everloot',1)", (band, cls))
        repo.conn.execute("INSERT INTO disenchant_material VALUES (?,?,1.0,1.5)", (band, MAT))
    # a recipe that makes OUT (crafted-from cost comes from the core file's recipes)
    pid = repo.profession_id("Engineering")
    repo.upsert_recipe(recipe_id=1, name="Widget", profession_id=pid, reagents=[(MAT, 2)], outputs=[(OUT, 1, 1)],
                       source="test", verification="confirmed")
    cid = repo.upsert_character("Crafter", "us", faction="horde")
    repo.set_known_recipes(cid, {1}, NOW)
    repo.set_profession(cid, pid, 1, 300, NOW)
    # what you care about: MAT on the watchlist, OUT in the cart, WAND on the AH, BAG and ARMOR in your bags
    repo.conn.execute("INSERT INTO watchlist (market_id, item_key, created_at) VALUES (?,?,?)", (M, str(MAT), NOW))
    repo.set_setting("cart", [{"k": "c1", "id": OUT, "q": 2, "max": 3500, "from": "horde", "to": "", "sell": 0, "group": "item"}])
    repo.conn.execute("INSERT INTO own_auction (character_id, house, market_id, auction_id, item_id, quantity, buyout, status, "
                      "time_left_s, seen_at) VALUES (?,?,?,?,?,?,?,?,?,?)", (cid, "f", M, 77, WAND, 1, 9500, 0, 3600, NOW - HR))
    for iid, q in ((BAG, 40), (ARMOR, 1)):
        repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (cid, "bags", iid, q, NOW - HR))
    for i, (kind, q, gross) in enumerate((("sale", 10, 7000), ("sale", 5, 3800), ("expired", 5, 0))):
        repo.conn.execute("INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, item_name, quantity, "
                          "gross, cut, net, fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                          (cid, kind, NOW - (i + 1) * DAY_MS, M, MAT, "Synthetic Dust", q, gross, gross // 20,
                           gross - gross // 20, f"fp{i}"))
    _hourly(repo, MAT, 600, cheap_hour=4, dear_hour=20)
    repo.commit()
    svc = Services(repo, clock=lambda: NOW)
    svc.refresh_rollups(NOW - 20 * DAY_MS)
    return svc


@pytest.fixture(scope="module")
def world(tmp_path_factory, monkeypatch_module):
    d = tmp_path_factory.mktemp("intel")
    db = str(d / "w.db")
    svc = build_world(db)
    data = H.build_data([("intel", intel)], svc=svc, now_ms=NOW, full=True)
    yield svc, data, db, d


@pytest.fixture(scope="module")
def monkeypatch_module():
    mp = pytest.MonkeyPatch()
    mp.setattr(intel, "_tz", lambda: TZ)            # hours in UTC here, so the test can name the hours
    mp.setattr(intel, "LIMIT", 4)                   # 6 candidates: the cap shows
    mp.setattr(intel, "HOURS_LIMIT", 3)             # the 4th row gets hr = false
    yield mp
    mp.undo()


def rows_of(data):
    return {r["item"]: r for r in data["ext"]["intel"]["houses"]["horde"]["rows"]}


# ── what is exported ────────────────────────────────────────────────────────
def test_exports_the_items_that_matter_capped_with_the_total(world):
    svc, data, *_ = world
    sec = data["ext"]["intel"]
    assert sec["v"] == intel.VERSION == 1 and sec["t"] == NOW // 1000 and sec["tz"] == "UTC"
    h = sec["houses"]["horde"]
    rows = rows_of(data)
    # cart, watchlist and your auctions always make the cut; then the most valuable of bags and deals
    assert {OUT, MAT, WAND} <= set(rows) and len(h["rows"]) == 4
    assert NOT_EXPORTED not in rows
    assert rows[OUT]["w"].startswith("c") and rows[MAT]["w"] == "w" and rows[WAND]["w"] == "a"
    assert h["total"] >= 5                                            # BAG, ARMOR (bags) cut: "top 4 of N"
    assert [r.get("hr") is False for r in h["rows"]] == [False, False, False, True]
    for r in h["rows"]:
        assert r["id"] == str(r["item"]) and r["n"].startswith("Synthetic")
        assert {"cf", "fl"} <= set(r)                                 # every row carries its trust badge


def test_uncapped_export_has_bags_and_deals(world, monkeypatch):
    svc, data, *_ = world
    monkeypatch.setattr(intel, "LIMIT", 60)
    full = rows_of(H.build_data([("intel", intel)], svc=svc, now_ms=NOW, full=True))
    assert "i" in full[BAG]["w"] and full[BAG]["q"] == 40 and "i" in full[ARMOR]["w"]
    deals = {d["id"] for d in data["markets"]["horde"]["deals"]}
    for iid in deals:
        assert iid in full and "d" in full[iid]["w"]
    assert NOT_EXPORTED not in full or "d" in full[NOT_EXPORTED]["w"]


def test_wands_cannot_be_disenchanted_bracers_can(world, monkeypatch):
    svc, *_ = world
    monkeypatch.setattr(intel, "LIMIT", 60)
    rows = rows_of(H.build_data([("intel", intel)], svc=svc, now_ms=NOW, full=True))
    assert rows[WAND].get("dx") == 1 and "de" not in rows[WAND]
    de = svc.disenchant_value(M, ARMOR)
    assert rows[ARMOR]["de"] == de["value"] and rows[ARMOR]["dn"] == de["net"] and "dx" not in rows[ARMOR]
    assert de["value"] == round(1.5 * svc.unit_price(M, MAT))        # 1.5 Dust per disenchant, at this house


def test_section_is_within_its_budget(world):
    svc, data, *_ = world
    size = len(datafile.to_lua(data["ext"]["intel"], 1).encode())
    assert size < intel.BUDGET and "warn" not in data["ext"]["intel"]
    # a full house (LIMIT rows, every field) stays within the budget for three houses
    r = max(data["ext"]["intel"]["houses"]["horde"]["rows"], key=lambda r: len(datafile.to_lua(r, 2)))
    assert len(datafile.to_lua(r, 2)) * intel.LIMIT * 3 < intel.BUDGET * 2


# ── parity: the same id, the same numbers as the dashboard ─────────────────
def check_parity(app: App, market_id: str, row: dict, tz=TZ):
    key = row["id"]
    d = app.dispatch("GET", f"/api/items/{key}", {"market": market_id}, b"")
    a, sq, bq = d["analysis"], d["sell_quote"], d["buy_quote"]
    assert row.get("s") == sq["value"]
    tf = row_fields({"conf": sq["confidence"], "age": sq["age_s"], "basis": sq["basis"], "flags": sq["flags"]})
    assert {k: row.get(k) for k in tf} == tf                                   # same badge: cf, fl, ag, vd
    assert row.get("b") == bq["value"]
    if bq["value"] is not None:
        assert row["bc"] == round(bq["confidence"] * 100)
    assert row.get("mv") == (a["market_value"] if a["live"] else None)
    assert row.get("mn") == (a["current_min"] if a["live"] else None)
    assert row.get("md") == a["hist_median_30d"] and row.get("av") == a["hist_avg_30d"]
    assert row.get("dh", 0) == a["days_of_history"]
    for k, t in (("t7", "7d"), ("t30", "30d")):
        assert row.get(k) == (None if a["trends"].get(t) is None else round(a["trends"][t], 3))
    hist = [x["market_value"] for x in d["history"] if x["day"] >= d["history"][-1]["day"] - 30 and x["market_value"]] \
        if d["history"] else []
    if hist:
        assert row["lo"] == min(hist) and row["hi"] == max(hist)
    dem = a["demand"] or {}
    assert row.get("d") == (None if dem.get("units_per_day") is None else round(dem["units_per_day"], 1))
    assert row.get("dl") == (None if dem.get("lo80") is None else round(dem["lo80"], 1))
    de = d["disenchant"]
    assert row.get("de") == (de["value"] if de else None) and row.get("dn") == (de["net"] if de else None)
    assert row.get("vs") == ((d["meta"] or {}).get("vendor_sell") or None)
    ys = d["your_sales"]
    if ys and ys["sold"]:
        assert row["ys"] == {k: v for k, v in {"n": ys["sold"], "a": ys["avg_unit"], "st": ys["sell_through"],
                                               "net": ys["net"]}.items() if v is not None}
    else:
        assert "ys" not in row
    hrs = app.dispatch("GET", f"/api/items/{key}/hours", {"market": market_id, "tzoffset": str(tz[1]),
                                                           **({"tz": tz[0]} if tz[0] else {})}, b"")
    if row.get("hr") is False:
        pass                                           # not computed for this row (beyond HOURS_LIMIT)
    elif not hrs.get("days"):
        assert "hr" not in row
    else:
        hr = row["hr"]
        assert hr["n"] == hrs["days"] and hr.get("cf") == round(hrs["trust"]["conf"] * 100)
        b, s = hrs["best"]["buy"], hrs["best"]["sell"]
        if b and s:
            assert (hr["b"], hr["br"], hr["s"], hr["sr"]) == (b["hour"], round(b["rel"], 3), s["hour"], round(s["rel"], 3))
        else:
            assert "b" not in hr
    return d, hrs


def test_same_id_same_numbers_as_the_dashboard(world):
    svc, data, db, _ = world
    app = App(db, clock=lambda: NOW)
    rows = rows_of(data)
    for r in rows.values():
        check_parity(app, M, r)
    # the hour-of-day pattern the user asked for: buy around 04:00, sell around 20:00 (UTC here)
    hr = rows[MAT]["hr"]
    assert (hr["b"], hr["s"]) == (4, 20) and hr["br"] < 0 < hr["sr"] and hr["n"] >= 14 and hr["cf"] >= 55
    ys = rows[MAT]["ys"]
    assert ys["n"] == 15 and ys["a"] == round(10800 / 15) and ys["st"] == round(15 / 20, 3)
    assert rows[MAT]["t7"] > 0                                         # rising 2% a day


def test_real_database_parity():
    db = os.environ.get("GOLDINTEL_PARITY_DB")
    if not db or not Path(db).exists():
        pytest.skip("set GOLDINTEL_PARITY_DB to a COPY of a real database (e.g. of /tmp/dv2.db)")
    for orig in ("/tmp/dv2.db", "/tmp/prof/audit-base.db"):
        assert not Path(orig).exists() or not Path(db).samefile(orig), "use a copy: the app migrates what it opens"
    repo = SQLiteRepository(db)
    newest = repo.one("SELECT MAX(observed_at) t FROM ingest_batch WHERE complete=1")["t"]
    now = newest + 600_000
    svc = Services(repo, clock=lambda: now)
    houses = {}
    for kind in ("horde", "alliance", "neutral"):
        m = repo.one("SELECT p.market_id FROM price_daily p JOIN market k USING (market_id) WHERE k.faction=? "
                     "GROUP BY p.market_id ORDER BY COUNT(*) DESC LIMIT 1", (kind,))
        if m:
            houses[kind] = m["market_id"]
    data = H.core_file(now, houses)
    for kind, m in houses.items():           # some items to export: the most-listed ones stand in for deals
        data["markets"][kind]["deals"] = [{"id": int(r["item_key"])} for r in repo.query(
            "SELECT item_key, MAX(units_listed) u FROM price_daily WHERE market_id=? AND day>=? AND instr(item_key,'|')=0 "
            "GROUP BY item_key ORDER BY u DESC LIMIT 12", (m, now // DAY_MS - 30))]
    from goldintel.companion import ingame
    ext, rep = ingame.build_sections(svc, now, houses, data, [("intel", intel)], strict=True)
    assert rep.sections["intel"]["ok"] and rep.sections["intel"]["bytes"] < intel.BUDGET
    app = App(db, clock=lambda: now)
    tz = intel._tz()
    n = 0
    for kind, m in houses.items():
        for r in ext["intel"]["houses"][kind]["rows"][:8]:
            check_parity(app, m, r, tz)
            n += 1
    assert n > 0


# ── the harness: the real file, rendered by the mock client ────────────────
@needs_lua
def test_tab_renders_rows_detail_and_one_press_search(world):
    svc, data, _, d = world
    p = d / datafile.FILE
    datafile.write(p, data)
    snap = H.render_tab(p, "TabIntel", ah_open=True, script=f'''return function(ns, snap)
      local pg = ns.shell.page("TabIntel")
      local out = {{ detail = pg.detail:Snapshot().rows }}
      -- pick the watched item by clicking its row (the mock shows one line: put it there, then click)
      local line = pg.list.lines[1]
      for _, r in ipairs(pg.list.view) do if r.item == {MAT} then line.data = r end end
      line:Click()
      out.picked = pg.detail:Snapshot().rows
      -- one Search press: one AH request
      local n = #MOCK.calls
      line.buttons[1]:Click()
      out.ah = #MOCK.calls - n
      -- an item outside the export
      ns.intel.show({NOT_EXPORTED})
      out.missing = pg.detail:Snapshot().rows
      out.bar = GoldIntelFrame.bar.main:GetText()
      return out
    end''')
    assert snap["state"] == "ok" and not snap["errors"], snap["errors"]
    assert "top 4 of" in snap["header"]
    names = [r[0] for r in snap["tables"][0]["rows"]]
    assert "Synthetic Dust" in names and "Synthetic Widget" in names and len(names) == 4
    s = snap["script"]
    picked = {k: v for k, v in s["picked"]}
    assert picked["Item"].startswith("Synthetic Dust") and "watchlist" in picked["Item"]
    row = rows_of(data)[MAT]
    assert picked["Best hours"].startswith("buy ~04:00") and "sell ~20:00" in picked["Best hours"]
    assert "(UTC)" in picked["Best hours"]
    assert "Your sales (30 d)" in picked and picked["Your sales (30 d)"].startswith("15 sold")
    assert "7d +" in picked["30-day trend"]
    assert str(row["cf"]) + "%" in picked["Resale value"]
    assert s["ah"] == 1
    missing = {k: v for k, v in s["missing"]}
    assert missing["Item"] == "Synthetic Nothing" or missing["Item"].startswith("item ")
    assert "Not in export" in missing and f"#/item/{NOT_EXPORTED}" in missing["In the app"]
    assert s["bar"] == "Show in the app"


@needs_lua
def test_detail_shows_crafted_cost_wand_and_vendor(world, monkeypatch):
    svc, _, _, d = world
    monkeypatch.setattr(intel, "LIMIT", 60)
    data = H.build_data([("intel", intel)], svc=svc, now_ms=NOW, full=True)
    p = d / "full" / datafile.FILE
    p.parent.mkdir(exist_ok=True)
    datafile.write(p, data)
    snap = H.render_tab(p, "TabIntel", script=f'''return function(ns, snap)
      local pg = ns.shell.page("TabIntel")
      local out = {{}}
      for _, id in ipairs({{ {OUT}, {WAND}, {ARMOR} }}) do
        ns.intel.show(id)
        local t = {{}}
        for _, l in ipairs(pg.detail:Snapshot().rows) do t[l[1]] = l[2] end
        out[tostring(id)] = t
      end
      return out
    end''')
    assert not snap["errors"], snap["errors"]
    out, wand, armor = (snap["script"][str(i)] for i in (OUT, WAND, ARMOR))
    cost, profit = (int(x) for x in data["markets"]["horde"]["recipes"][1].split(",")[:2])
    assert cost > 0 and "in materials" in out["Crafted from"] and out["Vendor pays"]
    assert wand["Disenchant"] == "can't be disenchanted (wand)"
    assert "after the cut" in armor["Disenchant"] and armor["You hold"] == "1"
