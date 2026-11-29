"""EDGE: fresh install (empty DB, no SV, no data file): every GET route, plus odd inputs."""
import re, traceback, time
from common import *
from goldintel.api.server import App, ApiError
db = fresh_db("fresh")
app = App(db)
SAMPLE = {"key": "2589", "eid": "1", "rid": "1", "pid": "1"}
res = {"ok": 0, "api": [], "err": []}
def call(path, q=None):
    try:
        app.dispatch("GET", path, q or {}, b"")
        return "ok", None
    except ApiError as e:
        return "api", f"{e.status if hasattr(e,'status') else ''} {e}"
    except Exception as e:
        return "err", f"{type(e).__name__}: {e} @ {traceback.extract_tb(e.__traceback__)[-1].filename.split('/src/')[-1]}:{traceback.extract_tb(e.__traceback__)[-1].lineno}"
gets = [pat.pattern for m, pat, fn in app.routes if m == "GET"]
print("GET routes:", len(gets))
def concrete(p):
    p = re.sub(r"\(\?P<(\w+)>[^)]*\)(\?)?(\))?", lambda m: SAMPLE.get(m.group(1), "1"), p)
    p = p.replace("(?:\\|[\\w:.;=,-]+)?", "").replace("\\", "")
    return p.rstrip("$").lstrip("^")
t0 = time.time()
for p in gets:
    path = concrete(p)
    k, msg = call(path)
    if k != "ok": print(f"  [{k}] GET {path}: {msg}")
    res[k if k != "ok" else "ok"] = res[k] + 1 if k == "ok" else res[k] + [path]
print("fresh: ok", res["ok"], "api-errors", len(res["api"]), "500s", len(res["err"]), f"({time.time()-t0:.1f}s)")
# odd inputs on the item/detail family and numeric params
odd = []
for key in ["0", "00", "99999999999999999999", "9223372036854775808", "2589|sfx:--5", "2589|sfx:", "2589|bz:;", "2589|x"]:
    for suffix in ("", "/signals", "/hours"):
        odd.append((f"/api/items/{key}{suffix}", {}))
for q in [{"days": "-5"}, {"days": "0"}, {"days": "99999999999"}, {"days": "abc"}, {"limit": "-1"}, {"limit": "999999999"},
          {"market": "nope"}, {"market": ""}, {"item": "abc"}, {"item": "-1"}, {"horizon": "-3"}, {"capital": "-1"},
          {"min_roi": "nan"}, {"min_roi": "inf"}, {"max_share": "-1"}, {"depth": "999"}, {"character": "abc"}]:
    for path in ["/api/items", "/api/sales", "/api/item-sales", "/api/swing", "/api/cross-ah", "/api/shuffles", "/api/ledger",
                 "/api/scorecard", "/api/flips", "/api/best-days", "/api/craft-tracker", "/api/items/2589"]:
        odd.append((path, q))
bad = 0
for path, q in odd:
    k, msg = call(path, q)
    if k == "err":
        bad += 1
        print(f"  [500] GET {path} {q}: {msg}")
print("odd inputs:", len(odd), "500s:", bad)
