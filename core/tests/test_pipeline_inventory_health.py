"""Inventory health: days of cover, aged stock and return per strategy, from real-shaped records
(inventory snapshots, auction mail, tracker removals, demand rows)."""
from goldintel.db.repository import SQLiteRepository
from goldintel.inventory_health import inventory_health
from goldintel.market.demand import add_rows
from goldintel.markets import canonical_market
from goldintel.services import Services

D = 86_400_000
T0 = 1_795_000_000_000
N, HO = "forever.us.pvp.neutral", "forever.us.pvp.horde"
NOW = T0 + 20 * D


def price(repo, item, value, day):
    repo.save_price_daily({"market_id": HO, "item_key": str(item), "day": day, "min_unit": value, "p10_unit": value,
                           "median_unit": value, "mean_unit": value, "max_unit": value, "market_value": value,
                           "units_listed": 50, "listings": 5, "snapshots": 24, "outliers_removed": 0,
                           "sources": "blizzard_api", "confidence": 1, "computed_at": 1})


def build():
    repo = SQLiteRepository()
    for f in ("neutral", "horde"):
        repo.upsert_market(canonical_market("us", "pvp", f))
    cid = repo.upsert_character("Grukk", "us", faction="horde")
    for iid, name, sell in ((2589, "Linen Cloth", 13), (2772, "Iron Ore", 25), (4306, "Silk Cloth", 38), (6948, "Hearthstone", None)):
        repo.upsert_item(iid, name=name, vendor_sell=sell, source="addon", updated_at=T0)
    mails = [  # (kind, day, market, item, qty, gross, cut)
        ("purchase", 0, N, 2589, 40, 4000, None),       # linen at 100 each (Neutral)
        ("sale", 3, HO, 2589, 20, 4000, 200),           # cross-AH: 20 sold at Horde, 190 each net
        ("purchase", 2, HO, 2772, 10, 3000, None),      # iron ore 300 each
        ("sale", 6, HO, 2772, 5, 2000, 100),            # resale: 5 at 380 net
        ("purchase", 1, HO, 4306, 30, 3000, None)]      # silk 100 each, never sold (aged)
    repo.conn.executemany(
        "INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, item_name, quantity, gross, cut, "
        "deposit, net, counterparty, fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [(cid, k, T0 + d * D, m, i, None, q, g, c, None, None, None, f"m{n}") for n, (k, d, m, i, q, g, c) in enumerate(mails)])
    # 2 of the remaining iron ore vendored (got 50 back), 3 linen disenchanted... (linen can't, but the tracker takes any reason)
    repo.conn.execute("INSERT INTO tracker_removal (tracker, item_id, quantity, reason, value, created_at) VALUES "
                      "('flip', 2772, 2, 'vendored', 50, ?)", (T0 + 7 * D,))
    # bags recorded after everything: 20 linen, 3 ore, 30 silk, a hearthstone (no price at all)
    for iid, q in ((2589, 20), (2772, 3), (4306, 30), (6948, 1)):
        repo.conn.execute("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)", (cid, "bags", iid, q, T0 + 8 * D))
    today = NOW // D
    for d in range(5):
        price(repo, 2589, 200, today - d)
        price(repo, 4306, 400, today - d)
    # demand: linen sells ~40/day, silk ~1/day (14 days of hourly pairs)
    row = lambda sales: [sales, int(sales), int(sales), 0, int(sales), 0, 0, max(1, int(sales)), 23 * 3_600_000, 23, 0, 3_600_000, 0]  # noqa: E731
    for d in range(14):
        add_rows(repo, HO, today - d, "own", {"2589": row(40.0), "4306": row(1.0)})
    repo.commit()
    return repo


def test_inventory_health():
    repo = build()
    d = inventory_health(Services(repo, lambda: NOW), HO, 90)
    items = {e["item_id"]: e for e in d["items"]}
    linen, silk, ore, hs = items[2589], items[4306], items[2772], items[6948]
    assert linen["value"] == 20 * 200 and linen["value_basis"] == "AH"
    assert 0 < linen["sizing_per_day"] < 40 and linen["days_of_cover_you"] < 30 and not linen["overstocked"]
    assert silk["sizing_per_day"] < 1.5 and silk["days_of_cover_you"] > 30 and silk["overstocked"]
    # 2026-12 (docs/ECONOMICS_CHANGES.md): silk has 5 listings at the house in this fixture, so the unmeasured
    # share is 1 / (5 + 1), not the flat 25% this line used: cover at your share 240.0 -> 359.9 days
    assert silk["share"] == round(1 / 6, 4) and silk["share_basis"] == "assumed from 5 competing listings"
    assert silk["days_of_cover_you"] == round(30 / (silk["sizing_per_day"] * silk["share"]), 1) == 359.9
    assert ore["value_basis"] == "vendor" and ore["days_of_cover"] is None      # no AH price or demand
    assert hs["value"] is None and d["summary"]["unvalued_items"] == 1
    assert d["summary"]["overstocked_items"] == 1 and d["summary"]["overstocked_value"] == 30 * 400

    aged = {a["item_id"]: a for a in d["aged"]}
    assert aged[4306]["source"] == "flip" and aged[4306]["qty"] == 30 and aged[4306]["aged"]
    assert aged[4306]["days_held"] == 19.0 and aged[4306]["cost"] == 3000

    st = {s["strategy"]: s for s in d["strategies"]}
    assert st["cross_ah"]["trades"] == 1 and st["cross_ah"]["cost"] == 2000 and st["cross_ah"]["profit"] == 3800 - 2000
    assert st["cross_ah"]["avg_days_held"] == 3.0
    assert st["cross_ah"]["roi_per_day"] == round(1800 / (2000 * 3), 5)
    assert st["flip"]["trades"] == 1 and st["flip"]["profit"] == 1900 - 1500
    assert st["vendor"]["units"] == 2 and st["vendor"]["cost"] == 600 and st["vendor"]["profit"] == 50 - 600
    assert st["craft"]["trades"] == 0 and st["craft"]["roi"] is None
    assert st["disenchant"]["trades"] == 0


def test_api_and_empty_database(tmp_path):
    from goldintel.api.server import App
    db = str(tmp_path / "e.db")
    SQLiteRepository(db).close()
    out = App(db).dispatch("GET", "/api/inventory-health", {}, b"")
    assert out["items"] == [] and out["aged"] == [] and out["summary"]["value"] == 0
    assert all(s["trades"] == 0 for s in out["strategies"])
