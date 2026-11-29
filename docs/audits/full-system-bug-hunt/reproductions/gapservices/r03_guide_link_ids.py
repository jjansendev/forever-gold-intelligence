"""SVC: add_guide_link derives the id from a slug of the URL cut to [8:90]: different links collide,
INSERT OR IGNORE drops the second, and the call returns the FIRST guide as if it were saved."""
from common import *
repo = SQLiteRepository(); svc = Services(repo)
a = svc.add_guide_link("https://forum.example.com/t/gold-guide?page=1", "Page one", None)
b = svc.add_guide_link("https://forum.example.com/t/gold-guide?page=2", "Page two", None)
print("ids:", a["guide_id"], "|", b["guide_id"])
long = "https://www.wowhead.com/classic/guide/professions/making-gold-with-alchemy-and-herbalism-in-classic-era-"
c = svc.add_guide_link(long + "part-1", "Part 1", None)
d = svc.add_guide_link(long + "part-2", "Part 2", None)
print("long ids equal:", c["guide_id"] == d["guide_id"], "returned title for part 2:", d["title"], d["url"][-6:])
e = svc.add_guide_link("https://a.com/x_y", "x_y", None); f = svc.add_guide_link("https://a.com/x-y", "x-y", None)
print("x_y vs x-y:", e["guide_id"], f["guide_id"], "->", f["title"])
print("rows:", repo.one("SELECT COUNT(*) n FROM guide WHERE origin='user'")["n"])
