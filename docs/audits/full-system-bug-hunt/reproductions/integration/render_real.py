"""Open every in-game tab with the user's REAL GoldIntelData.lua in the mock client (tabharness), and
report errors and row counts. python3 -I render_real.py"""
import sys, json
sys.path.insert(0, "/home/claude/bughunt/src/core/tests"); sys.path.insert(0, "/home/claude/bughunt/src/core"); sys.path.insert(0, "/home/claude/bughunt/src/tools")
from ingame_harness import render_tab
EV = "/home/claude/bughunt/evidence/GoldIntelData.lua"
for tab in sys.argv[1:]:
    for ah in (False, True):
        snap = render_tab(EV, tab, now=1795902268 + 600, faction="Alliance", ah_open=ah)
        def count(o, d=0):
            if isinstance(o, dict): return {k: count(v, d+1) for k, v in o.items()} if d < 1 else (len(o) if isinstance(o, (list, dict)) else o)
            return len(o) if isinstance(o, list) else o
        print(tab, "ah_open" if ah else "", "errors:", snap.get("errors"), "keys:", list(snap)[:12])
        s = json.dumps(snap)[:400]
        print("   ", s)
