"""Extract App.routes (instantiating App on a temp db, like tools/gen_api_docs.py) and cross-reference
with every /api/ path that web/app.js, tools/ui_smoke.js, the tests and the windows/mac launchers mention."""
import json, re, sys, tempfile
from pathlib import Path
SRC = Path("/home/claude/bughunt/src")
sys.path.insert(0, str(SRC / "core"))
sys.dont_write_bytecode = True
from goldintel.api.server import App
with tempfile.TemporaryDirectory() as d:
    app = App(str(Path(d) / "r.db"))
    routes = [(m, p.pattern, getattr(fn, "__name__", "")) for m, p, fn in app.routes]
pats = [(m, re.compile(p), p, h) for m, p, h in routes]
js = (SRC / "web/app.js").read_text()
# api("..."), post("..."), apiFetch("..."), template literals, hoursCard(...)
calls = []
for i, line in enumerate(js.splitlines(), 1):
    for mm in re.finditer(r'(api|post|apiFetch|fetch|hoursCard|del|postForm|apiRaw|upload)\s*\(\s*([`"\'])(/api/[^`"\']*)', line):
        fn, q, path = mm.group(1), mm.group(2), mm.group(3)
        calls.append((i, fn, path))
    for mm in re.finditer(r'[`"\'](/api/[^`"\'\s]*)', line):
        calls.append((i, "literal", mm.group(1)))
def norm(path):
    p = path.split("?")[0]
    p = re.sub(r"\$\{[^}]*\}", "1", p)
    p = p.rstrip("/") if p != "/api/" else p
    return p
used = {}
unmatched = []
for i, fn, path in calls:
    p = norm(path)
    method_guess = "POST" if fn == "post" else ("GET" if fn in ("api", "apiFetch", "hoursCard") else "?")
    if p.endswith("/") or p.endswith('" +') :
        pass
    hits = [(m, raw) for m, rx, raw, h in pats if rx.match(p) and (method_guess == "?" or m == method_guess)]
    anym = [(m, raw) for m, rx, raw, h in pats if rx.match(p)]
    if not anym:
        # prefix (string concatenation like "/api/items/" + key)
        pref = [(m, raw) for m, rx, raw, h in pats if raw.startswith(re.escape(p).replace("\\/", "/")) or raw.startswith(p)]
        if pref:
            for k in pref: used.setdefault(k, []).append(i)
            continue
        unmatched.append((i, fn, path))
        continue
    if method_guess != "?" and not hits:
        unmatched.append((i, fn + "(method mismatch)", path))
    for k in (hits or anym):
        used.setdefault(k, []).append(i)
out = {"routes": routes, "used": {f"{m} {r}": v for (m, r), v in used.items()}, "unmatched": unmatched}
print("routes", len(routes))
print("used", len(used))
print("UNMATCHED app.js:")
for u in unmatched: print("  ", u)
print("ROUTES NOT REFERENCED BY app.js:")
for m, p, h in routes:
    if (m, p) not in used: print("  ", m, p, h)
json.dump(out, open("/home/claude/bughunt/work/inventory/routes.json", "w"), indent=1)
