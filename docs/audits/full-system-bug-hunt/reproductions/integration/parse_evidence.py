"""Parse the user's real GoldIntelData.lua with the app's own svparser and check every field's shape."""
import sys, json, collections
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.companion.svparser import parse_saved_variables
raw = open("/home/claude/bughunt/evidence/GoldIntelData.lua", "rb").read()
d = parse_saved_variables(raw)["GoldIntelData"]
print("bytes", len(raw), "top keys", list(d))
print("v", d["v"], "vm", d["vm"], "t", d["t"])
for k in d:
    v = d[k]
    print(f"  {k}: {type(v).__name__} {len(v) if hasattr(v,'__len__') else v}")
for kind, mk in d["markets"].items():
    print("market", kind, {k: (len(v) if hasattr(v, '__len__') and not isinstance(v,str) else v) for k, v in mk.items()})
    nf = collections.Counter(r.count(",") + 1 for r in mk["items"].values())
    print("   item row field counts", dict(nf))
    # field checks
    bad = []
    for iid, row in mk["items"].items():
        f = row.split(",")
        if not isinstance(iid, int): bad.append(("key", iid))
        for i in (0, 1, 2, 3):
            if f[i] and not f[i].lstrip("-").isdigit(): bad.append((iid, i, f[i]))
        if len(f) > 9 and f[9] and not f[9].isdigit(): bad.append((iid, "ag", f[9]))
    print("   bad", bad[:5], len(bad))
    mv_zero = [iid for iid, row in mk["items"].items() if row.split(",")[0] == "0"]
    print("   mv==0 rows", len(mv_zero), mv_zero[:5])
    print("   recipes sample", list(mk.get("recipes", {}).items())[:3])
    print("   deals sample", (mk.get("deals") or [None])[0])
    print("   cross sample", (mk.get("cross") or [None])[0])
for k in ("ack", "receipt", "fees", "durations", "post", "cb", "xs", "addon", "app", "de"):
    s = json.dumps(d.get(k), default=str)
    print(k, s[:600])
print("ext keys", {k: (list(v) if isinstance(v, dict) else v) for k, v in d["ext"].items()})
json.dump(d, open("evidence_parsed.json", "w"), default=str)
