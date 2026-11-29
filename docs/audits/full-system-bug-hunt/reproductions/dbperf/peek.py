import sys, os, json
sys.path.insert(0, "/home/claude/bughunt/src/core"); sys.path.insert(0, os.path.dirname(__file__))
import guard
from goldintel.api.server import App
clk=int(open("clock.txt").read())
app=App(sys.argv[1], clock=lambda: clk)
out=app.compute_get(sys.argv[2], dict(x.split("=",1) for x in (sys.argv[3] if len(sys.argv)>3 else "").split("&") if x))
s=json.dumps(out, default=str); print(len(s)); print(s[:1500])
