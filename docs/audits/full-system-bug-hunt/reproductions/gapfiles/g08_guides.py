"""guides/service._add_feed_guide claim regex on common title forms."""
import re, sys, json
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.guides import service
pat = r"(\d{2,4})\s*(?:g|gold)\s*(?:/|per|an?)\s*(?:h|hr|hour)"   # copied from service.py:_add_feed_guide
for t in ["Make 300 gold per hour in WoW Forever", "1,200 gold/hr Forever farm", "10000g/h WoW Forever?!",
          "1.5k gold an hour forever"]:
    m = re.search(pat, t, re.I)
    print(f"{t!r:45} -> claimed_gph copper = {int(m.group(1)) * 10000 if m else None}")
doc = json.load(open("/home/claude/bughunt/src/core/goldintel/guides/library.json"))
print("library.json:", len(doc["sources"]), "sources,", len(doc["guides"]), "guides; keys ok:",
      all(g["source"] in {s["key"] for s in doc["sources"]} for g in doc["guides"]),
      "ids unique:", len({g["id"] for g in doc["guides"]}) == len(doc["guides"]))
