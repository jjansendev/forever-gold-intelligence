"""AH -> vendor trades only on a vendor price your client confirmed, and not when the market says otherwise
(market/vendor_check.py; the 2026-12-07 report: Bottled Screams at 2g 50s while 895 sat under it)."""
from __future__ import annotations

from goldintel.db.repository import SQLiteRepository
from goldintel.market import vendor_check as vc

DAY = 86_400_000
NOW = 20_430 * DAY + 3_600_000
M = "forever.us.pvp.horde"


def _repo(tmp_path):
    r = SQLiteRepository(str(tmp_path / "g.db"))
    r.upsert_item(1, name="Fresh client", vendor_sell=25000, source="addon", verification="confirmed", updated_at=NOW - DAY)
    r.upsert_item(2, name="Old client", vendor_sell=25000, source="addon", verification="confirmed", updated_at=NOW - 12 * DAY)
    r.upsert_item(3, name="Game files", vendor_sell=25000, source="forever_client", verification="reported", updated_at=NOW)
    r.upsert_item(4, name="Old but quiet", vendor_sell=25000, source="addon", verification="confirmed", updated_at=NOW - 12 * DAY)
    for item in (1, 2):
        for d in (1, 2, 3):
            r.conn.execute("INSERT INTO price_daily (market_id, item_key, day, min_unit, units_listed, listings, snapshots, "
                           "outliers_removed, sources, confidence, computed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                           (M, str(item), 20_430 - d, 24_000, 800, 40, 3, 0, "addon", 0.8, NOW))
    r.commit()
    return r


def test_doubts(tmp_path):
    r = _repo(tmp_path)
    rows = [{"item_id": i, "vendor_sell": 25000, "units": 895} for i in (1, 2, 3)] + \
           [{"item_id": 4, "vendor_sell": 25000, "units": 5}]
    vc.check(r, M, rows, NOW)
    by = {x["item_id"]: x for x in rows}
    assert by[1]["vendor_doubt"] is None, "a client reading from yesterday stands"
    assert by[1]["vendor_basis"] == "client" and by[1]["vendor_days_under"] == 3
    assert "probably pays less" in by[2]["vendor_doubt"] and "12 days ago" in by[2]["vendor_doubt"]
    assert by[3]["vendor_basis"] == "catalog" and "not confirmed by your WoW client" in by[3]["vendor_doubt"]
    assert by[4]["vendor_doubt"] is None, "a few units under the price: no dispute"
    r.close()
