"""INT: GoldIntelData.vendor (in-game 'Vendor sells for') is the vendor's price per PURCHASE (a stack of
unit_qty), the app's own vendor_buy_prices is per unit. python3 -I vendor_units.py"""
import sys
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.companion.importer import import_export
from goldintel.db.repository import SQLiteRepository
repo = SQLiteRepository()
sv = b'''GoldIntelDB = { ["schema"] = 2, ["accountKey"] = "a", ["savedAt"] = 1795600100,
 ["vendors"] = { [3076] = { ["name"] = "Ammo vendor", ["t"] = 1795600000, ["items"] = { [2512] = { 10, 200, 0 } } } } }'''
import_export(repo, sv)
row = repo.one("SELECT price, unit_qty FROM vendor_price WHERE item_id=2512")
print("stored: price", row["price"], "for", row["unit_qty"], "units")
# the exact query datafile.build uses for out['vendor'] (datafile.py:446)
r = repo.one("SELECT item_id, MIN(price) p FROM vendor_price WHERE limited=0 AND price>0 GROUP BY item_id")
print("GoldIntelData.vendor[2512] (per unit in Tooltip.lua 'Vendor sells for'):", r["p"])
print("app vendor_buy_prices()[2512] (per unit):", repo.vendor_buy_prices()[2512][0])
