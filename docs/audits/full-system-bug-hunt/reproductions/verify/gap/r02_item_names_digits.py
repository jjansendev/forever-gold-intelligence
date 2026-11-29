"""SVC: item_names (GET /api/item-names) crashes on unicode digits and on huge digit strings."""
from common import *
repo = SQLiteRepository(); svc = Services(repo)
for q in ["²", "12", "١٢", "9" * 30]:
    try:
        print(repr(q), "->", svc.item_names(q))
    except Exception as e:
        print(repr(q), "-> EXC", type(e).__name__, e)
# through the HTTP dispatcher: what status does the user get?
from goldintel.api.server import App, ApiError
import tempfile, os
p = os.path.join(tempfile.mkdtemp(dir=WORK, prefix="db_"), "e.db")
app = App(p)
s = app.services()
for q in ["²", "9" * 30]:
    try:
        out = app.compute_get("/api/item-names", {"q": q})
        print("HTTP", repr(q), "ok", out)
    except ApiError as e:
        print("HTTP", repr(q), "ApiError", e.status, e)
    except Exception as e:
        print("HTTP", repr(q), "unhandled ->", type(e).__name__, e)
