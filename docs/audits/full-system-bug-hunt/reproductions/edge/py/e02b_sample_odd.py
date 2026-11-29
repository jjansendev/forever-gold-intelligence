"""EDGE: odd inputs on a populated sample DB (tools/make_sample_db.py)."""
import re, traceback, time
from common import *
from make_sample_db import build as make_db
from goldintel.api.server import App, ApiError
db = make_db(fresh_db("sample"))
app = App(db)
def call(method, path, q=None, body=b""):
    try:
        r = app.dispatch(method, path, q or {}, body)
        return "ok", r
    except ApiError as e:
        return "api", f"{getattr(e,'status','')} {e}"
    except Exception as e:
        tb = traceback.extract_tb(e.__traceback__)[-1]
        return "err", f"{type(e).__name__}: {str(e)[:120]} @ {tb.filename.split('/src/')[-1]}:{tb.lineno}"
SAMPLE = {"key": "2589", "eid": "1", "rid": "1", "pid": "1"}
def concrete(p):
    p = re.sub(r"\(\?P<(\w+)>[^)]*\)(\?)?(\))?", lambda m: SAMPLE.get(m.group(1), "1"), p)
    return p.replace("(?:\\|[\\w:.;=,-]+)?", "").replace("\\", "")
gets = [concrete(pat.pattern) for m, pat, fn in app.routes if m == "GET"]
n500 = 0
for p in gets:
    k, msg = call("GET", p)
    if k == "err": n500 += 1; print(f"  [500] GET {p}: {msg}")
print("sample DB, plain GETs:", len(gets), "500s:", n500)
odd = []
for key in ["0", "00", "99999999999999999999", "9223372036854775808", "2589|sfx:--5", "2589|sfx:", "2589|bz:;", "2589|x", "2589|sfx:5"]:
    for suffix in ("", "/signals", "/hours"):
        odd.append((f"/api/items/{key}{suffix}", {}))
QS = [{"days": "-5"}, {"days": "0"}, {"days": "99999999999"}, {"days": "abc"}, {"limit": "-1"}, {"limit": "999999999"},
      {"market": "nope"}, {"market": ""}, {"item": "abc"}, {"item": "-1"}, {"item": "99999999999999999999"}, {"horizon": "-3"},
      {"horizon": "100000"}, {"capital": "-1"}, {"min_roi": "nan"}, {"min_roi": "inf"}, {"min_roi": "-inf"}, {"max_share": "-1"},
      {"max_share": "nan"}, {"depth": "999"}, {"depth": "-1"}, {"character": "abc"}, {"character": "-1"}, {"level": "-1"},
      {"q": "%"}, {"q": "_"}, {"q": "'"}, {"q": "x" * 5000}, {"tz": "Mars/Base"}, {"tz_offset": "99999"}, {"tz_offset": "abc"}]
paths = [p for p in gets if "{" not in p]
for q in QS:
    for path in paths:
        odd.append((path, q))
bad = {}
for path, q in odd:
    k, msg = call("GET", path, q)
    if k == "err":
        bad.setdefault(msg, []).append(f"{path} {q}")
print("odd inputs:", len(odd), "500 kinds:", len(bad))
for m, l in bad.items():
    print("  [500]", m, "\n        e.g.", l[:4], f"(+{len(l)-4})" if len(l) > 4 else "")
