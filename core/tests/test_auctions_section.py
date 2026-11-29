"""In-game "My auctions & trackers" tab (P5-05): the section (companion/ingame/auctions.py), its parity with
the dashboard's API, the in-game requests, and the tab rendered by the mock client (TabAuctions.lua).
All ids, names and prices are SYNTHETIC."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ingame_harness as H  # noqa: E402
import test_cross_ah as X  # noqa: E402

from goldintel.companion import importer  # noqa: E402
from goldintel.companion.ingame import auctions  # noqa: E402
from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel.ingest.service import IngestService  # noqa: E402
from goldintel.market.history import DAY_MS  # noqa: E402
from goldintel.markets import canonical_market  # noqa: E402
from goldintel.services import Services  # noqa: E402

needs_lua = pytest.mark.skipif(not H.luarun.find_lib(), reason="liblua 5.4 not installed")

NOW, HR = X.NOW, X.H
HORDE, NEUTRAL = X.HORDE, X.NEUTRAL
UNDER, CHEAPEST, FLIPPED, CRAFTED = X.CHEAP_AT_HORDE, X.SAME, X.CHEAP_AT_NEUTRAL, 9_100_005
HOUSES = {"horde": HORDE, "neutral": NEUTRAL}


def make(path=":memory:", extra_auctions=0, extra_mail=0, extra_watch=0):
    repo = SQLiteRepository(str(path))
    for f in ("horde", "neutral"):
        repo.upsert_market(canonical_market("us", "pvp", f))
    ing = IngestService(repo, clock=lambda: NOW)
    for d in range(6, -1, -1):
        ts = NOW - d * DAY_MS - HR
        X.scan(ing, HORDE, ts, {FLIPPED: 3000, UNDER: 1000, CHEAPEST: 2000, X.STALE: 1000}, f"h{d}")
        X.scan(ing, NEUTRAL, ts - HR, {FLIPPED: 1000, UNDER: 4000, CHEAPEST: 2000}, f"n{d}")
    c = repo.conn
    c.execute("INSERT INTO character (character_id, name, region) VALUES (1, 'Tester', 'us'), (2, 'Alt', 'us')")
    for iid, name in ((UNDER, "Undercut Ore"), (CHEAPEST, "Cheapest Cloth"), (FLIPPED, "Flipped Dust"), (CRAFTED, "Gizmo")):
        repo.upsert_item(iid, source="test", updated_at=NOW, name=name)
    own = [  # character, house, market, auction id, item, qty, buyout, status, time left, seen, unit
        (1, "f", HORDE, 101, UNDER, 5, 7500, 0, 43200, NOW - HR, 1500),           # undercut: ~1000 listed
        (1, "f", HORDE, 102, CHEAPEST, 1, 1900, 0, 3600, NOW - HR, 1900),         # the cheapest
        (1, "f", HORDE, 103, FLIPPED, 2, 6000, 1, None, NOW - HR, 3000),          # sold: money in the mailbox
        (2, "n", NEUTRAL, 201, UNDER, 1, 4500, 0, 14400, NOW - 3 * HR, 4500),     # another character and house
        # (time left at the save > the time since: still listed; GB-170 drops auctions past their time left)
    ]
    own += [(2, "n", NEUTRAL, 300 + i, CHEAPEST, 1, 2500 + i, 0, 18000, NOW - 4 * HR, 2500 + i) for i in range(extra_auctions)]
    c.executemany("INSERT INTO own_auction (character_id, house, market_id, auction_id, item_id, quantity, buyout, status, "
                  "time_left_s, seen_at, unit_price) VALUES (?,?,?,?,?,?,?,?,?,?,?)", own)
    mail = [  # character, kind, at, market, item, name, qty, gross, cut, deposit, net
        (1, "purchase", NOW - 3 * DAY_MS, NEUTRAL, FLIPPED, "Flipped Dust", 10, 10000, None, None, None),
        (1, "sale", NOW - DAY_MS, HORDE, FLIPPED, "Flipped Dust", 4, 12000, 600, 0, 11400),
        (1, "expired", NOW - 2 * DAY_MS, HORDE, CHEAPEST, "Cheapest Cloth", 1, None, None, None, None),
        (1, "cancelled", NOW - 2 * DAY_MS + HR, HORDE, CHEAPEST, "Cheapest Cloth", 1, None, None, None, None),
        (1, "sale", NOW - 12 * HR, HORDE, CRAFTED, "Gizmo", 1, 5000, 250, 0, 4750),
    ]
    mail += [(1, "expired", NOW - 5 * DAY_MS + i * 60_000, HORDE, CHEAPEST, "Cheapest Cloth", 1, None, None, None, None)
             for i in range(extra_mail)]
    c.executemany("INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, item_name, quantity, gross, "
                  "cut, deposit, net, fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                  [m + (f"fp{i}",) for i, m in enumerate(mail)])
    # what you still hold, recorded after the purchase and the craft (open positions are capped at it)
    c.executemany("INSERT INTO inventory_snapshot VALUES (1, 'bags', ?, ?, ?)",
                  [(FLIPPED, 6, NOW - 6 * HR), (CRAFTED, 2, NOW - 6 * HR)])
    pid = repo.profession_id("Engineering")
    repo.upsert_recipe(recipe_id=7, name="Gizmo", profession_id=pid, reagents=[(UNDER, 2)], outputs=[(CRAFTED, 1, 1)],
                       source="test", verification="confirmed")
    c.execute("INSERT INTO craft_log VALUES (1, 7, 3, ?, 'c1')", (NOW - 2 * DAY_MS,))
    watch = [(HORDE, str(CHEAPEST), NOW - DAY_MS), (NEUTRAL, str(FLIPPED), NOW - 2 * DAY_MS)]
    watch += [(HORDE, str(9_300_000 + i), NOW - 3 * DAY_MS) for i in range(extra_watch)]
    c.executemany("INSERT INTO watchlist (market_id, item_key, created_at) VALUES (?,?,?)", watch)
    repo.commit()
    svc = Services(repo, clock=lambda: NOW)
    svc.refresh_rollups(NOW - 10 * DAY_MS)
    return svc


def section(svc):
    data = H.build_data([("auctions", auctions)], svc=svc, now_ms=NOW, houses=HOUSES)
    return data["ext"]["auctions"]


def by_id(rows):
    return {r["id"]: r for r in rows}


# ── the section ────────────────────────────────────────────────────────────
def test_shape_trust_and_order():
    sec = section(make())
    assert sec["v"] == auctions.VERSION and sec["t"] == NOW // 1000
    assert set(sec) >= {"mine", "sum", "sales", "stot", "hist", "track", "tsum", "watch", "done"}
    mine = sec["mine"]["rows"]
    assert [r["id"] for r in mine] == ["a:1:101", "a:2:201", "a:1:102", "a:1:103"]       # undercut (newest first), active, sold
    u = mine[0]
    assert u["item"] == UNDER and u["n"] == "Undercut Ore" and u["ch"] == "Tester" and u["h"] == "horde"
    assert u["uc"] == 1 and u["u"] == 1500 and u["ub"] == 1500 - u["cn"] > 0 and u["st"] == "a"
    assert {"cf", "fl"} <= set(u) and 0 <= u["cf"] <= 100                                 # active: the sell quote's trust
    sold = mine[-1]
    assert sold["st"] == "s" and "cf" not in sold and sold["net"] == round(6000 * 0.95)  # actual: no badge
    assert mine[1]["h"] == "neutral" and mine[1]["uc"] == 1 and mine[2].get("uc") is None
    assert sec["sum"]["active"] == 3 and sec["sum"]["undercut"] == 2
    hist = sec["hist"]["rows"]
    assert [h["k"] for h in hist][:2] == ["sale", "sale"] and hist[0]["at"] == (NOW - 12 * HR) // 1000
    assert all(h["id"].startswith("m:") for h in hist)
    track = by_id(sec["track"]["rows"])
    f = track[f"f:{FLIPPED}"]
    assert f["k"] == "flip" and f["q"] == 6 and f["c"] == 1000 and f["ru"] == 4
    assert f["rp"] == 11400 - 4000                                         # realised: 4 x (3000 - 5% cut) - 4 x 1000
    assert f["ep"] == (f["nu"] - 1000) * 6 and f["sh"] == "horde"         # projected: the 6 still held
    cr = track[f"c:{CRAFTED}"]
    assert cr["k"] == "craft" and cr["q"] == 2 and cr["ru"] == 1 and cr["rc"] == "Gizmo"
    w = by_id(sec["watch"]["rows"])
    assert set(w) == {f"w:{HORDE}:{CHEAPEST}", f"w:{NEUTRAL}:{FLIPPED}"}
    assert w[f"w:{HORDE}:{CHEAPEST}"]["h"] == "horde" and w[f"w:{HORDE}:{CHEAPEST}"]["m"] == HORDE


def test_caps_and_budget_with_full_lists():
    sec = section(make(extra_auctions=80, extra_mail=60, extra_watch=60))
    assert len(sec["mine"]["rows"]) == auctions.LIMIT_MINE and sec["mine"]["total"] == 84
    assert sec["mine"]["rows"][0]["id"] == "a:1:101"                         # the cap keeps the undercut first
    assert len(sec["hist"]["rows"]) == auctions.LIMIT_HIST and sec["hist"]["total"] > auctions.LIMIT_HIST
    assert len(sec["watch"]["rows"]) == auctions.LIMIT_WATCH and sec["watch"]["total"] == 62
    from goldintel.companion import ingame
    size = ingame._size(sec)
    assert size < auctions.BUDGET, size                                      # every list full: still in budget
    assert "warn" not in sec


# ── parity with the dashboard (the same id shows the same numbers) ─────────
def test_same_ids_same_numbers_as_the_api(tmp_path):
    from goldintel.api.server import App
    path = tmp_path / "parity.db"
    svc = make(path)
    sec = section(svc)
    app = App(str(path), clock=lambda: NOW)

    def get(p, q=None):
        return app.dispatch("GET", p, q or {}, b"")

    api = get("/api/my-auctions")
    rows = by_id(sec["mine"]["rows"])
    assert len(rows) == len(api["auctions"])
    for a in api["auctions"]:
        r = rows[auctions.mine_id(a)]
        assert (r["item"], r["q"], r["u"], r["b"], r.get("net"), r.get("cn"), r.get("ub"), r.get("ep"), r.get("ce"),
                r.get("ua"), r.get("tl"), r.get("ds")) == \
               (a["item_id"], a["quantity"], a["unit"], a["buyout"], a["net"], a["cheapest"], a["undercut_by"],
                a["expected_profit"], a["cost_each"], a["units_ahead"], a["time_left_h"], a["days_to_sell"])
        assert r["st"] == ("s" if a["status"] == "sold" else "a") and bool(r.get("uc")) == bool(a["undercut"])
        if a["status"] != "sold":
            assert r["cf"] == round(a["conf"] * 100)
    for k_api, k_sec in (("active", "active"), ("undercut", "undercut"), ("listed_value", "lv"), ("sold_waiting", "sw"),
                         ("expected_profit", "ep"), ("deposit_cost", "dc")):
        assert (api[k_api] or 0) == (sec["sum"].get(k_sec) or 0), k_api

    api = get("/api/sales")
    rows = by_id(sec["sales"]["rows"])
    for s in api["items"]:
        r = rows[auctions.sale_id(s)]
        assert (r["sold"], r["net"], r["gross"], r["exp"], r["cxl"], r.get("avg"), r.get("st")) == \
               (s["sold"], s["net"], s["gross"], s["expired"], s["cancelled"], s["avg_unit"], s["sell_through"])
    assert sec["stot"]["net"] == api["totals"]["net"] and sec["stot"]["st"] == api["totals"]["sell_through"]
    hist = by_id(sec["hist"]["rows"])
    for m in api["recent"][:auctions.LIMIT_HIST]:
        r = hist[f"m:{m['mail_id']}"]
        assert (r["k"], r["q"], r.get("g"), r.get("net"), r["at"]) == (m["kind"], m["quantity"], m["gross"], m["net"],
                                                                      m["occurred_at"] // 1000)

    track = by_id(sec["track"]["rows"])
    ft = get("/api/flip-tracker", {"days": "60"})
    for p in ft["open"]:
        r = track[auctions.track_id("flip", p["item_id"])]
        assert (r["q"], r["c"], r["ep"], r["nu"]) == (p["qty"], p["avg_cost"], p["expected_profit"], p["sell"]["net_unit"])
    assert sec["tsum"]["flip"]["profit"] == ft["all"]["profit"] and sec["tsum"]["flip"]["oe"] == ft["open_expected"]
    assert sum(f["profit"] for f in ft["flips"] if f["item_id"] == FLIPPED) == track[f"f:{FLIPPED}"]["rp"]
    ct = get("/api/craft-tracker", {"days": "60"})
    for s in ct["open"]:
        r = track[auctions.track_id("craft", s["item_id"])]
        assert (r["q"], r.get("c"), r.get("ep")) == (s["qty"], s["avg_cost"], s["expected_profit"])
    assert sec["tsum"]["craft"]["profit"] == ct["summary"]["profit"]

    w = by_id(sec["watch"]["rows"])
    api_w = get("/api/watchlist")
    assert len(api_w) == len(w)
    for x in api_w:
        r = w[auctions.watch_id(x["market_id"], x["item_key"])]
        assert (r.get("v"), bool(r["lv"]), r.get("ob")) == (x["value"], x["live"], (x["observed_at"] or 0) // 1000 or None)


# ── requests from the game ─────────────────────────────────────────────────
def _sv(reqs: str) -> bytes:
    return ('GoldIntelDB = { ["schema"] = 2, ["tabReq"] = { ' + reqs + ' } }').encode()


def test_requests_apply_once_and_come_back_as_done():
    svc = make()
    repo = svc.repo
    t = NOW // 1000
    reqs = (f'{{ ["k"] = "t1", ["op"] = "watch", ["id"] = {UNDER}, ["m"] = "{HORDE}", ["t"] = {t} }}, '
            f'{{ ["k"] = "t2", ["op"] = "unwatch", ["id"] = {FLIPPED}, ["m"] = "{NEUTRAL}", ["t"] = {t} }}, '
            f'{{ ["k"] = "t3", ["op"] = "remove", ["id"] = {FLIPPED}, ["tr"] = "flip", ["q"] = 2, ["why"] = "used", ["t"] = {t} }}, '
            f'{{ ["k"] = "t4", ["op"] = "remove", ["id"] = {FLIPPED}, ["tr"] = "flip", ["q"] = 2, ["why"] = "nonsense" }}, '
            f'{{ ["k"] = "t5", ["op"] = "watch", ["id"] = {UNDER}, ["m"] = "nowhere" }}')
    rep = importer.import_export(repo, _sv(reqs))
    keys = {(w["market_id"], w["item_key"]) for w in repo.query("SELECT * FROM watchlist")}
    assert (HORDE, str(UNDER)) in keys and (NEUTRAL, str(FLIPPED)) not in keys
    rm = repo.query("SELECT * FROM tracker_removal")
    assert [(r["tracker"], r["item_id"], r["quantity"], r["reason"], r["note"]) for r in rm] == [("flip", FLIPPED, 2, "used", "in game")]
    assert rm[0]["created_at"] == t * 1000
    assert sum("in-game request t4" in w for w in rep.warnings) == 1 and sum("t5" in w for w in rep.warnings) == 1
    # the same file again (the watcher re-imports on every change): nothing applies twice
    importer.import_export(repo, _sv(reqs))
    assert len(repo.query("SELECT * FROM tracker_removal")) == 1
    sec = section(svc)
    assert set(sec["done"]) == {"t1", "t2", "t3", "t4", "t5"} and sec["last"]["ok"] == 3 and sec["last"]["bad"] == 2
    w = by_id(sec["watch"]["rows"])
    assert f"w:{HORDE}:{UNDER}" in w and f"w:{NEUTRAL}:{FLIPPED}" not in w
    # the removal reached the tracker: 2 fewer held
    assert by_id(sec["track"]["rows"])[f"f:{FLIPPED}"]["q"] == 4


def test_bad_request_lists_never_fail_the_import():
    svc = make()
    rep = importer.import_export(svc.repo, b'GoldIntelDB = { ["schema"] = 2, ["tabReq"] = "nope" }')
    assert any("not a list" in w for w in rep.warnings)
    rep = importer.import_export(svc.repo, _sv('{ ["op"] = "watch" }, 5'))         # no key: not applied, not answered
    assert not svc.repo.get_setting(auctions.DONE_KEY)


# ── the tab in the mock client (extension harness) ─────────────────────────
@needs_lua
def test_tab_renders_every_view_with_sources(tmp_path):
    p = H.write_file(tmp_path, [("auctions", auctions)], svc=make(), now_ms=NOW, houses=HOUSES)
    snap = H.render_tab(p, "TabAuctions", now=NOW // 1000 + 600)
    assert snap["state"] == "ok" and not snap["errors"], snap
    assert "TabAuctions" in snap["nav"] and snap["header"].startswith("Data as of") and "app" in snap["header"]
    mine = snap["tables"][0]
    assert mine["header"] == ["Item", "Qty", "Each", "Status", "Profit", "Source"]
    assert mine["actions"] == ["Cancel", "Check"]
    first = [H_plain(c) for c in mine["rows"][0]]
    assert first[0] == "Undercut Ore" and first[3].startswith("undercut") and first[5] == "70 min"     # the app saw it 1 h before its build, 10 min ago
    assert H_plain(mine["rows"][-1][3]) == "sold"
    script = '''return function(ns, snap)
      local out = {}
      for i = 2, 5 do ns.tabAuctions.select(i); out["v" .. i] = ns.tabs.snapshot("TabAuctions") end
      return out end'''
    s = H.render_tab(p, "TabAuctions", now=NOW // 1000 + 600, script=script)["script"]
    sales, hist, track, watch = (s[f"v{i}"]["tables"][i - 1] for i in range(2, 6))
    assert sales["rows"][0][0] == "Flipped Dust" and H_plain(sales["rows"][0][2]) == "1g 14s"            # 11400c net
    assert [H_plain(r[1]) for r in hist["rows"]][:2] == ["sold", "sold"]
    assert any(r[0] == "Flipped Dust" and r[1] == "flip" and r[2] == "6" for r in track["rows"])
    assert {r[0] for r in watch["rows"]} == {"Cheapest Cloth", "Flipped Dust"}
    assert watch["actions"] == ["Unwatch", "Search"]


@needs_lua
def test_tab_actions_one_press_and_queued_requests(tmp_path):
    p = H.write_file(tmp_path, [("auctions", auctions)], svc=make(), now_ms=NOW, houses=HOUSES)
    script = '''return function(ns, snap)
      local pg = ns.shell.page("TabAuctions")
      local out = {}
      -- Check on the undercut row: one search; the row click (a menu, never a press) none
      local line = pg.views.list[1].lines[1]
      local n = #MOCK.calls; line.buttons[2]:Click(); out.check = #MOCK.calls - n
      n = #MOCK.calls; line:GetScript("OnClick")(line, "LeftButton"); out.click = #MOCK.calls - n
      -- the action bar: Read my auctions (one press, one request)
      ns.shell.refresh()
      out.bar = _G.GoldIntelFrame.bar.main:GetText()
      n = #MOCK.calls; _G.GoldIntelFrame.bar.main:Click(); out.read = #MOCK.calls - n
      -- Unwatch on the watchlist: a mark (queued, no AH request)
      ns.tabAuctions.select(5)
      local w = pg.views.list[5]
      n = #MOCK.calls; w.lines[1].buttons[1]:Click(); out.unwatch = #MOCK.calls - n
      out.queued = #(GoldIntelDB.tabReq or {})
      out.op = GoldIntelDB.tabReq[1].op
      out.m = GoldIntelDB.tabReq[1].m
      return out end'''
    s = H.render_tab(p, "TabAuctions", now=NOW // 1000 + 600, ah_open=True, script=script)
    assert not s["errors"], s["errors"]
    out = s["script"]
    assert out["check"] == 1 and out["click"] == 0
    assert out["bar"] == "Read my auctions" and out["read"] == 1
    assert out["unwatch"] == 0 and out["queued"] == 1 and out["op"] == "unwatch" and out["m"] in (HORDE, NEUTRAL)


def H_plain(s: str) -> str:
    import re
    return re.sub(r"\|c[0-9a-fA-F]{8}|\|r", "", s)


@needs_lua
def test_full_data_file_with_the_section(tmp_path):
    """The real datafile.build with this module: its houses map the rows, the tab reads it."""
    p = H.write_file(tmp_path, [("auctions", auctions)], svc=make(), now_ms=NOW, full=True)
    text = p.read_text()
    assert "auctions" in text and "a:1:101" in text
    snap = H.render_tab(p, "TabAuctions", now=NOW // 1000 + 600)
    assert snap["state"] == "ok" and not snap["errors"] and len(snap["tables"][0]["rows"]) == 4


def test_request_answers_are_kept_and_exported_per_wow_account(tmp_path):
    """GB-075 (EDGE-010, e14): one 'done' list for every account, newest 100 exported: account A's
    answers were pushed out by B's, stayed queued in A's game and were applied again later."""
    from goldintel.companion.ingame.auctions import DONE_KEY, apply_requests, done_for_file
    from goldintel.db.repository import SQLiteRepository
    from goldintel.markets import canonical_market
    repo = SQLiteRepository(str(tmp_path / "e14.db"))
    m = canonical_market("us", "pvp", "horde")
    repo.upsert_market(m)
    repo.commit()
    now = 1_795_600_000_000
    A = [{"k": f"tA{i}", "op": "watch", "id": 1000 + i, "m": m.market_id, "t": now // 1000} for i in range(60)]
    B = [{"k": f"tB{i}", "op": "watch", "id": 2000 + i, "m": m.market_id, "t": now // 1000} for i in range(60)]
    apply_requests(repo, A, now, account="accA")
    apply_requests(repo, B, now + 1000, account="accB")
    exported = done_for_file(repo.get_setting(DONE_KEY))
    assert sum(k.startswith("tA") for k in exported) == 60 and sum(k.startswith("tB") for k in exported) == 60
    # 300 more of B's: A's answers are still kept, so A's stale queue is not applied again
    apply_requests(repo, [{"k": f"tC{i}", "op": "unwatch", "id": 1, "m": m.market_id} for i in range(300)], now + 2000,
                   account="accB")
    repo.conn.execute("DELETE FROM watchlist WHERE item_key='1000'")
    repo.commit()
    assert apply_requests(repo, A, now + 3000, account="accA") == {"applied": 0, "skipped": 0}
    assert not repo.one("SELECT 1 FROM watchlist WHERE item_key='1000'")
    assert sum(k.startswith("tA") for k in done_for_file(repo.get_setting(DONE_KEY))) == 60
    repo.close()
