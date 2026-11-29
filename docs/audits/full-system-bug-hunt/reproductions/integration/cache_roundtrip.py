"""The quick write's JSON cache round trip on the user's REAL data file: parse it (svparser keeps int keys),
save_cache -> load_cache, compare, and render both. python3 -I cache_roundtrip.py"""
import sys, os
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.companion.svparser import parse_saved_variables
from goldintel.companion import datafile as DF
raw = open("/home/claude/bughunt/evidence/GoldIntelData.lua", "rb").read()
d = parse_saved_variables(raw)["GoldIntelData"]
db = "/home/claude/bughunt/work/integration/cache_rt.db"
DF.save_cache(db, d)
back = DF.load_cache(open(DF.cache_path(db)).read())
print("equal after round trip:", back == d)
a, b = DF.render(d), DF.render(back)
print("rendered identical:", a == b, "| bytes", len(a.encode()), "vs real file", len(raw))
# the real file vs the app's own renderer of the parsed file (writer is deterministic?)
print("re-render of parsed real file == real file:", a.encode() == raw)
if a.encode() != raw:
    import difflib
    for i, (x, y) in enumerate(zip(a.splitlines(), raw.decode().splitlines())):
        if x != y: print("  first diff line", i, x[:120], "|", y[:120]); break
# legacy (no _ik) cache path
import json
legacy = json.loads(open(DF.cache_path(db)).read()); legacy.pop("_ik")
lb = DF.load_cache(json.dumps(legacy))
diff = [k for k in d if lb.get(k) != d[k]]
print("legacy cache (no _ik) differs in top keys:", diff)
os.remove(DF.cache_path(db))
