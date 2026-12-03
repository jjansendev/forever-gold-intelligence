"""Features added for parity with Windows AH tools: depth costs, best days, vendor flips both ways,
shopping list, deal alerts (once, Mac/Discord), scorecard, my items, remote read-only view."""
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from make_sample_db import build  # noqa: E402

from goldintel.alerts import find_deals, notify  # noqa: E402
from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel.market.analysis import Listing, depth_costs  # noqa: E402
from goldintel.services import Services  # noqa: E402

MKT = "forever.us.pvp.horde"


@pytest.fixture()
def db(tmp_path):
    return build(str(tmp_path / "s.db"))


def test_depth_costs_walk_the_cheapest_listings():
    d = depth_costs([Listing(100, 3, 1), Listing(50, 2, 1), Listing(200, 200, 1)], (5, 20, 1000))
    assert d["5"] == {"total": 2 * 50 + 3 * 100, "avg": 80, "max_unit": 100}
    assert d["20"]["total"] == 100 + 300 + 15 * 200 and d["20"]["max_unit"] == 200
    assert d["1000"] is None and d["available"] == 205


def test_best_days_needs_two_weeks_and_finds_the_cheap_day(db):
    svc = Services(SQLiteRepository(db))
    w = svc.weekday_profile(MKT)
    assert w["available"] and len(w["relative"]) == 7 and w["labels"][0] == "Mon"
    assert w["relative"][w["cheapest_day"]] == min(v for v in w["relative"] if v is not None)
    assert svc.weekday_profile(MKT, "424242")["available"] is False


def test_ah_listings_below_vendor_price(db):
    repo = SQLiteRepository(db)
    svc = Services(repo)
    repo.conn.execute("UPDATE item SET vendor_sell=1000 WHERE item_id=9000001")     # vendor pays 10s; AH ~6s
    repo.commit()
    vf = svc.vendor_flips_both(MKT)
    ore = next(v for v in vf["ah_to_vendor"] if v["item_id"] == 9000001)
    assert ore["profit"] == ore["units"] * 1000 - ore["cost"] > 0 and ore["max_unit"] < 1000


def test_shopping_list_totals_and_crafts_cheaper_intermediates(db):
    repo = SQLiteRepository(db)
    svc = Services(repo)
    rid = svc.crafting(MKT)["all"][0]["recipe_id"]
    out = svc.shopping_list(MKT, [(rid, 10)], use_held=False)   # pricing; held: test_craft_budget
    assert out["buy"] and out["total_cost"] == sum(x["total"] or 0 for x in out["buy"])
    assert all(x["source"] in ("AH", "vendor", "unknown", "held") for x in out["buy"])
    assert out["crafts"][0]["kind"] == "requested" and out["crafts"][0]["crafts"] == 10
    line = out["buy"][0]
    if line["from_listings"]:
        assert line["max_unit"] >= line["ah_price"] * 0.5


def test_deals_are_announced_once_and_notified(db):
    repo = SQLiteRepository(db)
    svc = Services(repo)
    first = find_deals(svc)
    assert first and all(d["alert_key"] for d in first)
    assert find_deals(svc) == []                                     # same deals: not announced again
    calls, posted = [], []
    import goldintel.alerts as al
    monkey_platform = al.sys.platform
    al.sys.platform = "darwin"
    try:
        import os
        os.environ["DISCORD_WEBHOOK_URL"] = "https://discord.com/api/webhooks/1/abc"
        repo.set_setting("alerts", {"discord": True})
        sent = notify(repo, first, runner=lambda *a, **k: calls.append(a[0]), poster=lambda u, t: posted.append(t))
    finally:
        al.sys.platform = monkey_platform
        os.environ.pop("DISCORD_WEBHOOK_URL", None)
    assert sent == ["mac", "discord"] and calls[0][0] == "/usr/bin/osascript" and "Gold Intel" in calls[0][2]
    assert first[0]["title"] in posted[0]
    assert repo.one("SELECT notified FROM deal_alert WHERE alert_key=?", (first[0]["alert_key"],))["notified"] == "mac,discord"


def test_windows_toast_passes_text_via_environment(db):
    repo = SQLiteRepository(db)
    deals = find_deals(Services(repo))
    import goldintel.alerts as al
    calls = []
    saved = al.sys.platform
    al.sys.platform = "win32"
    try:
        sent = notify(repo, [{**deals[0], "title": 'Evil"; Remove-Item C:\\ #'}], runner=lambda *a, **k: calls.append((a[0], k)))
    finally:
        al.sys.platform = saved
    cmd, kw = calls[0]
    assert sent == ["windows"] and cmd[0] == "powershell"
    assert "Remove-Item" not in cmd[-1] and "Remove-Item" in kw["env"]["GI_TITLE"]


def test_scorecard_scores_old_signals(db):
    repo = SQLiteRepository(db)
    svc = Services(repo)
    now = svc.clock()
    row = repo.one("SELECT item_key, market_value FROM price_daily WHERE market_id=? AND day=? LIMIT 1",
                   (MKT, now // 86_400_000 - 20))
    repo.conn.execute("INSERT INTO deal_alert (alert_key, kind, market_id, item_key, title, value, created_at) "
                      "VALUES ('buy:x','buy_signal',?,?,'BUY x',?,?)",
                      (MKT, row["item_key"], int(row["market_value"] * 0.5), now - 20 * 86_400_000))
    repo.commit()
    sc = svc.scorecard(MKT)
    assert sc["evaluated"] == 1 and sc["wins"] == 1 and sc["signals"][0]["status"] == "win"


def test_my_items_includes_your_auctions(tmp_path):
    from goldintel.companion.importer import import_export
    repo = SQLiteRepository()
    sv = b'''GoldIntelDB = { ["schema"] = 1, ["characters"] = { ["Player-0-1"] = {
      ["info"] = { ["name"] = "Me", ["level"] = 30, ["faction"] = "horde", ["region"] = "us" },
      ["inventory"] = { ["auctions"] = { ["t"] = 1795000000, ["items"] = { [2589] = 40 } },
                        ["bags"] = { ["t"] = 1795000000, ["items"] = { [2589] = 5 } } } } } }'''
    import_export(repo, sv)
    mi = Services(repo).my_items(None)
    assert mi["items"][0]["total"] == 45 and "auctions" in mi["locations"]


def test_remote_view_is_paired_and_read_only(db, monkeypatch):
    import socket
    from http.server import ThreadingHTTPServer
    import goldintel.api.remote as rm
    from goldintel.api.server import App, make_handler
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setattr(rm, "PORT", port)
    monkeypatch.setenv("GOLDINTEL_REMOTE_BIND", "127.0.0.1")       # the sandbox may have no LAN address
    monkeypatch.setattr(rm, "ThreadingHTTPServer", lambda addr, h: ThreadingHTTPServer(("127.0.0.1", port), h))
    app = App(db)
    rc = rm.RemoteControl(app, make_handler)
    repo = app.services().repo
    try:
        st = rc.enable(repo, True)
        pin = st["pin"]
        assert len(pin) == rm.PIN_DIGITS and st["running"] and st["pin_active"]
        base = f"http://127.0.0.1:{port}"
        page = urllib.request.urlopen(base + "/api/status").read().decode()
        assert "Enter the PIN" in page                                    # not paired: pairing page only

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None
        bad = urllib.request.Request(base + "/remote/pair", data=b"pin=00000000" if pin != "00000000" else b"pin=11111111")
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(bad)
        assert e.value.code == 401
        op = urllib.request.build_opener(NoRedirect)
        with pytest.raises(urllib.error.HTTPError) as e:
            op.open(urllib.request.Request(base + "/remote/pair", data=f"pin={pin}".encode()))
        cookie = e.value.headers["Set-Cookie"].split(";")[0]
        assert cookie.startswith("gi_remote=")
        ok = urllib.request.urlopen(urllib.request.Request(base + "/api/status", headers={"Cookie": cookie}))
        assert json.loads(ok.read())["counts"]
        for path, method in (("/api/settings", "POST"), ("/api/secrets", "GET")):
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(urllib.request.Request(base + path, data=b"{}" if method == "POST" else None,
                                                              headers={"Cookie": cookie}, method=method))
            assert e.value.code == 403
        rc.new_pin(repo)                                                    # new PIN unpairs everyone
        page = urllib.request.urlopen(urllib.request.Request(base + "/api/status", headers={"Cookie": cookie})).read()
        assert b"Enter the PIN" in page
    finally:
        rc.enable(repo, False)


def test_my_items_says_auction_or_vendor(db):
    repo = SQLiteRepository(db)
    svc = Services(repo)
    k = repo.one("SELECT item_key, market_value FROM price_daily WHERE market_id=? AND instr(item_key,'|')=0 "
                 "ORDER BY day DESC, market_value DESC LIMIT 1", (MKT,))
    iid = int(k["item_key"])
    before = svc.my_items(MKT)
    char = repo.conn.execute("INSERT INTO character (name, region, faction) VALUES ('Me','us','horde')").lastrowid
    now = svc.clock()
    for item, vend in ((iid, 1), (90_000_001, 77)):
        repo.upsert_item(item, name=f"i{item}", source="addon", updated_at=now, vendor_sell=vend)
        repo.conn.execute("INSERT INTO inventory_snapshot (character_id, location, item_id, quantity, observed_at) "
                          "VALUES (?,?,?,?,?)", (char, "bags", item, 4, now))
    repo.commit()
    mi = svc.my_items(MKT)
    by = {e["item_id"]: e for e in mi["items"]}
    a, v = by[iid], by[90_000_001]
    assert a["verdict"] == "auction" and a["net_each"] < a["unit_value"] and a["over_vendor"] == a["net_each"] - 1
    assert v["verdict"] == "vendor" and v["net_each"] is None          # no AH price: vendor
    assert mi["best_total"] - before["best_total"] == a["net_each"] * 4 + 77 * 4
    assert mi["to_vendor"] == before["to_vendor"] + 1


def test_disenchant_value_and_my_items_verdict(db):
    from goldintel.market.disenchant import DisenchantTable
    repo = SQLiteRepository(db)
    svc = Services(repo)
    mats = [r["item_key"] for r in repo.query("SELECT DISTINCT item_key FROM price_daily WHERE market_id=? "
                                              "AND instr(item_key,'|')=0 LIMIT 2", (MKT,))]
    repo.conn.execute("INSERT INTO disenchant_band VALUES ('b1',4,2,5,20,'Uncommon armour 5-20',120,'everloot',1)")
    repo.conn.executemany("INSERT INTO disenchant_material VALUES ('b1',?,?,?)", [(int(mats[0]), 0.9, 1.5), (int(mats[1]), 0.3, 0.4)])
    now = svc.clock()
    repo.upsert_item(88_000_001, name="Green Bracers", quality=2, item_level=12, class_id=4, vendor_sell=1,
                     source="addon", updated_at=now)
    repo.upsert_item(88_000_002, name="Grey Bracers", quality=0, item_level=12, class_id=4, vendor_sell=1,
                     source="addon", updated_at=now)
    repo.commit()
    d = svc.disenchant_value(MKT, 88_000_001)
    p0, p1 = svc.unit_price(MKT, int(mats[0])), svc.unit_price(MKT, int(mats[1]))
    assert d["value"] == round(1.5 * p0 + 0.4 * p1) and d["net"] < d["value"] and d["windows"] == 120
    assert svc.disenchant_value(MKT, 88_000_002) is None
    assert DisenchantTable(repo).export()[0][:4] == [4, 2, 5, 20]
    # Not an enchanter: never "disenchant"; with Enchanting it beats the 1c vendor price.
    cid = repo.upsert_character("Me", "us", faction="horde")
    repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (cid, "bags", 88_000_001, 2, now))
    repo.commit()
    v = {e["item_id"]: e for e in svc.my_items(MKT)["items"]}[88_000_001]
    assert v["verdict"] == "vendor" and v["disenchant_net"] == d["net"]
    pid = repo.one("SELECT profession_id FROM profession WHERE name='Enchanting'")["profession_id"]
    repo.conn.execute("INSERT INTO character_profession (character_id, profession_id, skill, max_skill, observed_at) "
                      "VALUES (?,?,?,?,?)", (cid, pid, 50, 75, now))
    repo.commit()
    assert {e["item_id"]: e for e in svc.my_items(MKT)["items"]}[88_000_001]["verdict"] == "disenchant"
    assert svc.item_detail(MKT, "88000001")["disenchant"]["value"] == d["value"]


def test_item_finder_and_every_house(db):
    repo = SQLiteRepository(db)
    svc = Services(repo)
    k = repo.one("SELECT item_key FROM price_daily WHERE market_id=? AND instr(item_key,'|')=0 LIMIT 1", (MKT,))["item_key"]
    name = repo.items([int(k)])[int(k)]["name"]
    hits = svc.item_names(name[:4], MKT)
    assert any(h["item_id"] == int(k) and h["priced"] for h in hits)
    assert svc.item_names("a", MKT) == [] and svc.item_names(k, MKT)[0]["item_id"] == int(k)
    houses = svc.item_houses(MKT, k)
    assert houses and houses[0]["here"] and houses[0]["market_id"] == MKT
    ev = svc.upcoming_events()
    assert ev and all(e["days_until"] >= 0 for e in ev) and ev == sorted(ev, key=lambda e: e["day"])
