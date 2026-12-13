"""Your Auctionator scans from the addon's save (GoldIntelDB.atr) into auctionator_price: per house, newest wins,
bad entries skipped; shown beside Umbral's numbers; never published."""
from __future__ import annotations

from goldintel.companion.importer import import_export
from goldintel.db.repository import SQLiteRepository
from goldintel.sources import external_sales as xs

T1 = 1_797_180_000          # seconds (the addon's clock)


def sv(atr: str) -> bytes:
    return ('GoldIntelDB = { ["schema"] = 1, ["chars"] = { ["Tester-PvP"] = { ["info"] = { ["name"] = "Tester", '
            '["realm"] = "PvP", ["faction"] = "Horde", ["region"] = "us" } } }, ["atr"] = ' + atr + ' }').encode()


def test_kept_scans_import_and_the_newest_wins():
    repo = SQLiteRepository()
    rep = import_export(repo, sv('{ ["horde"] = { ["t"] = %d, ["n"] = 3, ["p"] = { [2589] = 95, [4306] = 700, '
                                 '[0] = 5, ["x"] = 1, [2996] = -3 } }, ["bogus"] = { ["t"] = 1 } }' % T1),
                         skip_unchanged=False)
    rows = {r["item_id"]: dict(r) for r in repo.query("SELECT * FROM auctionator_price")}
    assert set(rows) == {2589, 4306} and rows[2589]["price"] == 95 and rows[2589]["scanned_at"] == T1 * 1000
    assert rep.auctionator == 2
    assert "horde" in rows[2589]["market_id"]
    # an older scan never replaces a newer one; a newer one does
    import_export(repo, sv('{ ["horde"] = { ["t"] = %d, ["p"] = { [2589] = 50 } } }' % (T1 - 3600)), skip_unchanged=False)
    assert repo.one("SELECT price FROM auctionator_price WHERE item_id=2589")["price"] == 95
    import_export(repo, sv('{ ["horde"] = { ["t"] = %d, ["p"] = { [2589] = 80 } } }' % (T1 + 3600)), skip_unchanged=False)
    assert repo.one("SELECT price FROM auctionator_price WHERE item_id=2589")["price"] == 80


def test_never_published():
    assert "auctionator_price" in xs.NEVER_PUBLISH
