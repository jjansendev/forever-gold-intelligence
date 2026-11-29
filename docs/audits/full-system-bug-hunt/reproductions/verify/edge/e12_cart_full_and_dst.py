"""EDGE: (1) an in-game "Added ... to your cart" line refused by the app because its cart is full: the game is told to
drop it (cartDone) and does so silently at the next login. (2) hour-of-day: in-game profile uses a fixed UTC offset,
the dashboard the browser's zone (DST)."""
from common import *
from svgen import base, dump
from goldintel.db.repository import SQLiteRepository
from goldintel.companion.importer import import_export, CART_DONE_SETTING
from goldintel.companion.datafile import user_state
from goldintel.services import Services
p = fresh_db("cartfull"); repo = SQLiteRepository(p)
repo.set_setting("cart", [{"k": f"c{i}", "id": 9000001, "q": 1, "max": 100, "from": "horde", "to": "", "sell": 0,
                           "name": "", "group": "item", "why": ""} for i in range(100)])
db = base(); db["cartAdd"] = [{"k": "g17950100009000002", "id": 9000002, "q": 5, "max": 300, "at": "horde", "to": "", "g": "item", "w": "added in game"}]
rep = import_export(repo, dump(db))
print("import ok, warnings:", rep.warnings)
print("app cart lines:", len(repo.get_setting("cart")), "| in-game key in cart.done:", "g17950100009000002" in (repo.get_setting(CART_DONE_SETTING) or {}))
print("data file cartDone:", user_state(Services(repo), 1795010100000).get("cartDone"))
print("receipt for the game:", repo.get_setting("sv_receipt"))
repo.close()
# (2) DST
import datetime as dt
from zoneinfo import ZoneInfo
from goldintel.market.hours import _local_map, tz_from
h = int(dt.datetime(2026, 10, 20, 18, 0, tzinfo=dt.timezone.utc).timestamp() // 3600)   # before US DST ended (Nov 1)
ny = ZoneInfo("America/New_York")
fixed, _ = tz_from(None, int(dt.datetime(2026, 11, 28, tzinfo=ny).utcoffset().total_seconds() // 60))  # what intel._tz() gives on Nov 28
print("18:00 UTC on 2026-10-20 -> dashboard (IANA) local hour:", _local_map(h, h, ny)[h][1], "| in-game (fixed offset now):", _local_map(h, h, fixed)[h][1])
