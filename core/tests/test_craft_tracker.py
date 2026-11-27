"""Craft tracker: material cost per craft (what you paid first, then vendor/market), crafted units
matched to sales, unsold stock, per-recipe totals; the import of the addon's craft log."""
from goldintel.companion.importer import import_export
from goldintel.crafting.tracker import track
from goldintel.db.repository import SQLiteRepository
from goldintel.markets import canonical_market
from goldintel.services import Services

D = 86_400_000
T0 = 1_795_000_000_000
HO = "forever.us.pvp.horde"
BOLT, BAR, FLUX, SCOPE = 4359, 2840, 2880, 4371      # Handful of Bolts <- Copper Bar; scope needs Flux too


def setup(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "c.db"))
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    cid = repo.upsert_character("Me", "us", faction="horde")
    pid = repo.profession_id("Engineering")
    repo.upsert_recipe(recipe_id=3922, name="Handful of Copper Bolts", profession_id=pid, reagents=[(BAR, 1)],
                       outputs=[(BOLT, 2, 2)], source="test", verification="confirmed")
    repo.upsert_recipe(recipe_id=3925, name="Rough Copper Scope", profession_id=pid, reagents=[(BOLT, 1), (FLUX, 1), (9999, 1)],
                       outputs=[(SCOPE, 1, 1)], source="test", verification="confirmed")
    repo.add_vendor_price(1, "Vendor", FLUX, 100, 1, False, T0, "test")
    return repo, cid


def mail(repo, cid, kind, at, item, qty, gross, cut=None, fp=None):
    repo.conn.execute("INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, item_name, quantity, gross, "
                      "cut, deposit, net, counterparty, fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (cid, kind, at, HO, item, f"item {item}", qty, gross, cut, None, None, None, fp or f"{kind}{at}{item}"))


def test_craft_costs_sales_and_stock(tmp_path):
    repo, cid = setup(tmp_path)
    mail(repo, cid, "purchase", T0, BAR, 10, 1000)                       # 10 bars at 100 each
    repo.conn.execute("INSERT INTO craft_log VALUES (?,?,?,?,?)", (cid, 3922, 10, T0 + 1000, "a"))   # 10 crafts -> 20 bolts
    repo.conn.execute("INSERT INTO craft_log VALUES (?,?,?,?,?)", (cid, 3925, 1, T0 + 2000, "b"))    # a scope: item 9999 unpriced
    mail(repo, cid, "sale", T0 + D, BOLT, 15, 1500, cut=75)               # 15 bolts sold at 100 each, 5% cut
    repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (cid, "bags", BOLT, 4, T0 + 2 * D))
    repo.commit()
    t = track(Services(repo, lambda: T0 + 3 * D), 60)
    b = {x["recipe_id"]: x for x in t["batches"]}
    assert b[3922]["cost"] == 1000 and b[3922]["units"] == 20 and b[3922]["basis"] == ["bought"]
    assert b[3925]["cost"] is None and b[3925]["missing"] == [9999]       # never guessed
    s = t["sales"][0]
    assert s["qty"] == 15 and s["cost"] == 750 and s["proceeds"] == 1425 and s["profit"] == 675 and s["days"] == 1.0
    assert t["summary"]["profit"] == 675 and t["summary"]["crafts"] == 11
    r = {x["recipe_id"]: x for x in t["recipes"]}
    assert r[3922]["sold"] == 15 and r[3922]["profit"] == 675 and r[3925]["cost"] is None
    stock = {x["item_id"]: x for x in t["open"]}
    assert stock[BOLT]["qty"] == 4 and stock[BOLT]["avg_cost"] == 50     # 20 made, 15 sold, 1 went into the scope


def test_without_a_purchase_materials_use_vendor_or_market_value(tmp_path):
    repo, cid = setup(tmp_path)
    for day in range(10):
        repo.save_price_daily({"market_id": HO, "item_key": str(BAR), "day": T0 // D - day, "min_unit": 80, "p10_unit": 80,
                               "median_unit": 80, "mean_unit": 80, "max_unit": 80, "market_value": 80, "units_listed": 50,
                               "listings": 5, "snapshots": 24, "outliers_removed": 0, "sources": "blizzard_api",
                               "confidence": 1, "computed_at": 1})
    repo.conn.execute("INSERT INTO craft_log VALUES (?,?,?,?,?)", (cid, 3922, 5, T0, "a"))
    repo.commit()
    b = track(Services(repo, lambda: T0 + D), 60)["batches"][0]
    assert b["cost"] == 400 and b["basis"] == ["market value then"]


def test_addon_craft_log_import_grows_a_batch(tmp_path):
    repo, cid = setup(tmp_path)

    def sv(n):
        return (b'GoldIntelDB = { ["schema"] = 1, ["characters"] = { ["Me-Forever"] = { ["info"] = { ["name"] = "Me", '
                b'["realm"] = "Forever", ["region"] = "us", ["faction"] = "Horde" }, ["crafts"] = { { ["r"] = 3922, '
                b'["t"] = 1795000000, ["t2"] = 1795000030, ["n"] = ' + str(n).encode() + b' } } } } }')
    import_export(repo, sv(4))
    import_export(repo, sv(10))                                          # Create All kept going: same batch
    rows = repo.query("SELECT recipe_id, crafts, occurred_at FROM craft_log")
    assert [(r["recipe_id"], r["crafts"], r["occurred_at"]) for r in rows] == [(3922, 10, 1795000000000)]
