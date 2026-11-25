"""Auction mail from the addon (0.7.0+): imported once, mapped to the right house, summarised."""
from goldintel.companion.datafile import to_lua
from goldintel.companion.importer import import_export
from goldintel.db.repository import SQLiteRepository
from goldintel.services import Services

T = 1_795_600_000


def sv(extra_sales=()):
    return ("GoldIntelDB = " + to_lua({"schema": 1, "characters": {"Player-1": {
        "info": {"name": "Tess", "faction": "horde", "region": "us", "guid": "Player-1"},
        "sales": [{"t": T, "id": 2589, "name": "Linen Cloth", "qty": 20, "gross": 2000, "cut": 100, "net": 1900,
                   "deposit": 0, "buyer": "Bob", "house": "Horde Auction House"}, *extra_sales],
        "purchases": [{"t": T - 50, "name": "Iron Ore", "qty": 5, "paid": 2500, "house": "Blackwater Auction House"}],
        "returns": [{"t": T - 100, "id": 2589, "name": "Linen Cloth", "qty": 10, "why": "expired", "house": "Horde Auction House"}],
    }}, "scans": []})).encode()


def test_mail_imported_once_with_market_and_ids():
    repo = SQLiteRepository()
    repo.upsert_item(2772, name="Iron Ore", source="manual", updated_at=0)
    r1 = import_export(repo, sv())
    assert r1.mail == 3
    assert import_export(repo, sv()).mail == 0                       # same mail again: nothing new
    rows = {r["kind"]: r for r in repo.query("SELECT * FROM auction_mail")}
    assert rows["sale"]["market_id"] == "forever.us.pvp.horde" and rows["sale"]["net"] == 1900
    assert rows["purchase"]["market_id"] == "forever.us.pvp.neutral" and rows["purchase"]["item_id"] == 2772
    assert rows["expired"]["quantity"] == 10


def test_sales_summary_and_item_detail():
    repo = SQLiteRepository()
    import_export(repo, sv([{"t": T + 3600, "id": 2589, "name": "Linen Cloth", "qty": 10, "gross": 1200, "cut": 60,
                             "net": 1140, "house": "Horde Auction House"}]))
    s = Services(repo, clock=lambda: (T + 7200) * 1000).sales(30)
    linen = next(i for i in s["items"] if i["item_id"] == 2589)
    assert linen["sold"] == 30 and linen["avg_unit"] == round(3200 / 30) and linen["expired"] == 10
    assert linen["sell_through"] == round(30 / 40, 3)
    assert s["totals"]["net"] == 3040 and s["totals"]["paid"] == 2500
    assert len(s["recent"]) == 4


def test_search_scans_from_the_ah_panel_import_as_partial():
    repo = SQLiteRepository()
    data = ("GoldIntelDB = " + to_lua({"schema": 1, "characters": {"Player-1": {
        "info": {"name": "Tess", "faction": "horde", "region": "us", "guid": "Player-1"}}},
        "scans": [{"id": "Player-1-s1", "t": T, "tEnd": T + 30, "mode": "search", "status": "partial", "neutral": True,
                   "faction": "horde", "entries": ["2589,10,950,0,,,", "2589,5,500,0,,,", "2772,1,300,0,,,"]}]})).encode()
    rep = import_export(repo, data)
    assert rep.scans_imported == 1 and rep.scan_rows == 3
    b = repo.one("SELECT market_id, complete FROM ingest_batch")
    assert b["market_id"] == "forever.us.pvp.neutral" and b["complete"] == 0
    units = sorted(r["unit_buyout"] for r in repo.query("SELECT unit_buyout FROM auction_observation"))
    assert units == [95, 100, 300]
