"""INT: the dashboard saves its whole (stale) cart; a line the importer added from the game meanwhile is
deleted and tombstoned (cart.done), so the game drops it too. Uses the real App.dispatch, as the tests do.
python3 -I cart_race.py"""
import json, sys
sys.path.insert(0, "/home/claude/bughunt/src/core"); sys.path.insert(0, "/home/claude/bughunt/src/tools")
from make_sample_db import build as make_db
from goldintel.api.server import App
from goldintel.companion import importer as I
from goldintel.companion.datafile import user_state
from goldintel.services import Services
db = make_db("/home/claude/bughunt/work/integration/cartrace.db")
app = App(db)
call = lambda m, p, b=b"": app.dispatch(m, p, {}, b if isinstance(b, bytes) else json.dumps(b).encode())
repo = app.services().repo
repo.set_setting("cart", []); repo.set_setting(I.CART_DONE_SETTING, None); repo.commit()
# 1. the dashboard page loads the cart and adds a line (Cart.load / Cart.add in app.js)
mine = [{"k": "cweb1", "id": 2589, "q": 5, "max": 100, "from": "horde", "to": "", "group": "item", "why": ""}]
call("POST", "/api/cart", {"items": mine})
page_view = call("GET", "/api/cart")["items"]          # what the open page now holds
# 2. the game's save arrives: an addition made in game is appended to the app's cart
sv = (b'GoldIntelDB = { ["schema"] = 2, ["accountKey"] = "acc", ["savedAt"] = 1795600000, ["cartAdd"] = { { ["k"] = "g1795600000772", '
      b'["id"] = 2772, ["q"] = 20, ["max"] = 150, ["at"] = "horde", ["to"] = "", ["g"] = "item" } } }')
I.import_export(repo, sv)
print("after import, app cart keys:", [c["k"] for c in repo.get_setting("cart")])
# 3. the user changes a quantity on the still-open page: the page posts ITS list (no in-game line)
page_view[0]["q"] = 6
call("POST", "/api/cart", {"items": page_view})
print("after the page saves its edit, app cart keys:", [c["k"] for c in repo.get_setting("cart")])
print("cart.done (tombstones):", sorted(repo.get_setting(I.CART_DONE_SETTING) or {}))
print("GoldIntelData.cartDone sent to the game:", user_state(Services(repo), 1795600100000).get("cartDone"))
