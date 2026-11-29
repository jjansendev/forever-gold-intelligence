"""EDGE: one future-dated state record (inventory / own auctions / drops / gear) freezes that state:
every later, correct save is 'older than what is stored' and ignored. No upper bound is applied."""
from common import *
from svgen import base, dump
from goldintel.db.repository import SQLiteRepository
from goldintel.companion.importer import import_export
G = "Player-0-0A1B2C3D"
p = fresh_db("future")
repo = SQLiteRepository(p)
FUT = 1795010000 + 400 * 86400 * 365     # a stamp far in the future (e.g. a ms/s slip or a bad clock)
db = base(); c = db["characters"][G]
c["inventory"] = {"bags": {"t": FUT, "items": {9000001: 5}}}
c["owned"] = {"f": {"t": FUT, "list": ["9000001,5,500,0,3600,77,100"]}}
c["gear"] = {"t": FUT, "items": [{"s": 1, "id": 9000009}]}
db["savedAt"] = 1795010000
r1 = import_export(repo, dump(db)); print("save 1 (future-stamped state): ok, ack", r1.ack)
db = base(); c = db["characters"][G]; db["savedAt"] = 1795020000
c["inventory"] = {"bags": {"t": 1795019000, "items": {9000001: 40, 9000002: 7}}}
c["owned"] = {"f": {"t": 1795019000, "list": []}}
c["gear"] = {"t": 1795019000, "items": [{"s": 1, "id": 9000010}]}
r2 = import_export(repo, dump(db)); print("save 2 (correct, newer):", "older_ignored=", r2.older_ignored, "warnings=", r2.warnings)
print("bags now:", repo.query("SELECT item_id, quantity, observed_at FROM inventory_snapshot WHERE location='bags' ORDER BY observed_at DESC LIMIT 3"))
print("own auctions now:", repo.query("SELECT item_id, quantity, seen_at FROM own_auction"))
print("gear slot 1 now:", repo.query("SELECT item_id, observed_at FROM character_gear"))
repo.close()
