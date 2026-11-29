"""Does tools/bench_api.py time real work? Look at what dispatch returns for each page on the sample DB."""
import os, sys, time, json
sys.path.insert(0, "/home/claude/bughunt/src/core")
for k in ("GOLDINTEL_EVERLOOT", "GOLDINTEL_AHFYI_BACKFILL", "GOLDINTEL_GUIDES_FEED", "GOLDINTEL_HUB_WORKER", "GOLDINTEL_ALERTS"):
    os.environ[k] = "0"
from goldintel.api.server import App
app = App(sys.argv[1])
for path in ["/api/flips", "/api/scorecard", "/api/deals", "/api/crafting", "/api/flips", "/api/overview", "/api/overview"]:
    app._cache.clear()
    t = time.perf_counter(); r = app.dispatch("GET", path, {"market": "forever.us.pvp.horde"}, b""); dt = (time.perf_counter()-t)*1000
    body = r if isinstance(r, (dict, list)) else getattr(r, "__dict__", r)
    s = json.dumps(body, default=str)
    print(f"{path:16s} {dt:7.1f} ms  type={type(r).__name__} len={len(s)} head={s[:140]}")
print("memo attrs:", [a for a in dir(app) if "memo" in a.lower() or "cache" in a.lower()])
