"""Flip tracker: purchases matched to sales across houses (FIFO, other house first), open positions."""
from goldintel.db.repository import SQLiteRepository
from goldintel.flipping.tracker import match, track
from goldintel.markets import canonical_market
from goldintel.services import Services

D = 86_400_000
T0 = 1_795_000_000_000
N, HO = "forever.us.pvp.neutral", "forever.us.pvp.horde"


def mail(kind, at, market, item, qty, gross, cut=None, net=None, deposit=None, name="Linen"):
    return {"kind": kind, "occurred_at": at, "market_id": market, "item_id": item, "item_name": name, "quantity": qty,
            "gross": gross, "cut": cut, "net": net, "deposit": deposit}


def test_match_other_house_first_then_same_house():
    rows = [mail("purchase", T0, HO, 1, 10, 1000),            # 100 each at Horde
            mail("purchase", T0 + D, N, 1, 10, 500),          # 50 each at Neutral
            mail("sale", T0 + 2 * D, HO, 1, 15, 3000, cut=150)]   # 15 sold at Horde for 200 each, 5% cut
    flips, open_lots = match(rows)
    f = [x for x in flips if x["kind"] == "flip"][0]
    assert f["qty"] == 10 and f["bought_at"] == N and f["cost"] == 500 and f["proceeds"] == 1900 and f["profit"] == 1400
    r = [x for x in flips if x["kind"] == "resale"][0]
    assert r["qty"] == 5 and r["cost"] == 500 and r["days_held"] == 2.0
    assert sum(l["qty"] for l in open_lots[1]) == 5                 # 5 left of the Horde lot


def test_sale_proceeds_without_cut_use_net_minus_returned_deposit():
    flips, _ = match([mail("purchase", T0, N, 1, 1, 100), mail("sale", T0 + D, HO, 1, 1, None, net=260, deposit=20)])
    assert flips[0]["proceeds"] == 240 and flips[0]["profit"] == 140


def test_farmed_items_sold_without_a_purchase_are_ignored():
    flips, open_lots = match([mail("sale", T0, HO, 1, 5, 500, cut=25)])
    assert flips == [] and open_lots == {}


def test_track_open_positions_capped_by_what_you_hold(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "t.db"))
    for f in ("neutral", "horde"):
        repo.upsert_market(canonical_market("us", "pvp", f))
    cid = repo.upsert_character("Me", "us", faction="horde")
    now = T0 + 5 * D
    repo.conn.executemany(
        "INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, item_name, quantity, gross, cut, "
        "deposit, net, counterparty, fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [(cid, "purchase", T0, N, 2589, "Linen", 20, 2000, None, None, None, None, "a"),
         (cid, "purchase", T0, N, 2772, "Ore", 10, 5000, None, None, None, None, "b"),
         (cid, "sale", T0 + D, HO, 2589, "Linen", 5, 1000, 50, None, 950, None, "c")])
    # bags recorded after the purchases: 12 linen (3 used), no ore (vendored)
    repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (cid, "bags", 2589, 12, T0 + 2 * D))
    repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (cid, "bags", 4306, 1, T0 + 2 * D))
    for day in range(10):
        repo.save_price_daily({"market_id": HO, "item_key": "2589", "day": T0 // D - day, "min_unit": 200, "p10_unit": 200,
                               "median_unit": 200, "mean_unit": 200, "max_unit": 200, "market_value": 200, "units_listed": 50,
                               "listings": 5, "snapshots": 24, "outliers_removed": 0, "sources": "blizzard_api",
                               "confidence": 1, "computed_at": 1})
    repo.commit()
    t = track(Services(repo, lambda: now), 60)
    assert t["cross"]["flips"] == 1 and t["cross"]["profit"] == 950 - 500
    pos = {p["item_id"]: p for p in t["open"]}
    assert 2772 not in pos                                          # no longer held: dropped
    lin = pos[2589]
    assert lin["qty"] == 12 and lin["used_or_vendored"] == 3 and lin["avg_cost"] == 100
    assert lin["sell"]["market_id"] == HO and lin["sell"]["usual"] == 200
    assert lin["expected_profit"] == round((190 - 100) * 12)


def test_removals_take_units_off_open_positions(tmp_path):
    from goldintel.api.server import App
    db = str(tmp_path / "r.db")
    repo = SQLiteRepository(db)
    for f in ("neutral", "horde"):
        repo.upsert_market(canonical_market("us", "pvp", f))
    cid = repo.upsert_character("Me", "us", faction="horde")
    repo.conn.execute(
        "INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, item_name, quantity, gross, cut, "
        "deposit, net, counterparty, fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (cid, "purchase", T0, N, 2589, "Linen", 20, 2000, None, None, None, None, "a"))
    repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (cid, "bags", 2589, 20, T0 + D // 2))
    repo.commit()
    app = App(db, clock=lambda: T0 + D)
    r = app.dispatch("POST", "/api/tracker/remove", {}, b'{"tracker":"flip","item_id":2589,"quantity":8,"reason":"disenchanted","value":"3s"}')
    t = track(Services(SQLiteRepository(db), lambda: T0 + 2 * D), 60)
    assert {p["item_id"]: p["qty"] for p in t["open"]}[2589] == 12
    x = t["removed"][0]
    assert x["qty"] == 8 and x["cost"] == 800 and x["value"] == 300 and x["result"] == -500 and x["reason"] == "disenchanted"
    app.dispatch("POST", f"/api/tracker/remove/{r['removal_id']}/undo", {}, b"")
    t = track(Services(SQLiteRepository(db), lambda: T0 + 2 * D), 60)
    assert {p["item_id"]: p["qty"] for p in t["open"]}[2589] == 20 and not t["removed"]


def test_my_auctions_from_the_addon(tmp_path):
    from goldintel.companion.importer import import_export
    repo = SQLiteRepository(str(tmp_path / "a.db"))
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    repo.upsert_market(canonical_market("us", "pvp", "neutral"))
    # schema-1 lines hold the game's raw buyoutAmount: per unit for a commodity (2589, stackable in the
    # catalogue), the whole auction otherwise (2772: stack size 1); GI-031, market/owned.py
    sv = ('GoldIntelDB = {schema = 1, items = {[2589] = {name = "Linen Cloth", stack = 20}, [2772] = {name = "Ore", stack = 1}}, '
          'characters = {["Me-Forever"] = {info = {name = "Me", faction = "Horde", region = "us"}, '
          'owned = {f = {t = 1795000000, list = {"2589,20,4000,0,7200,111", "2589,5,500,1,0,112"}}, '
          'n = {t = 1795000000, list = {"2772,10,9000,0,3600,113"}}}}}}')
    import_export(repo, sv.encode())
    d = Services(repo, lambda: T0).my_auctions()
    by = {(a["item_id"], a["status"]): a for a in d["auctions"]}
    assert by[(2589, "active")]["unit"] == 4000 and by[(2589, "active")]["buyout"] == 80000
    assert by[(2589, "active")]["house"] == "faction" and by[(2772, "active")]["unit"] == 900
    assert by[(2589, "active")]["market_id"] == HO and by[(2589, "sold")]["status"] == "sold"
    assert by[(2772, "active")]["market_id"] == N and d["active"] == 2
