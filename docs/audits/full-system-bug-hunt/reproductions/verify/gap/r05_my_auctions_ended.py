"""SVC: my_auctions counts auctions that must have ended (seen days ago, past their time left) as active,
undercut and part of listed value / expected profit; alerts.py ignores the very same rows."""
from common import *
p = sample()
repo = SQLiteRepository(p); svc = Services(repo); now = svc.clock()
it = repo.one("SELECT CAST(item_key AS INTEGER) i, market_value mv FROM price_daily WHERE market_id=? AND instr(item_key,'|')=0 "
              "ORDER BY day DESC, units_listed DESC LIMIT 1", (MKT,))
repo.conn.execute("INSERT INTO character (name, region, faction, realm) VALUES ('Alt Surname','us','horde','')")
cid = repo.one("SELECT character_id FROM character WHERE name='Alt Surname'")["character_id"]
seen = now - 5 * 86_400_000                      # last save of that character: 5 days ago
repo.conn.execute("INSERT INTO own_auction (character_id, house, market_id, auction_id, item_id, quantity, buyout, status, "
                  "time_left_s, seen_at, unit_price) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (cid, "f", MKT, 999, it["i"], 1, int(it["mv"] * 3), 0, 2 * 3600, seen, int(it["mv"] * 3)))
repo.commit()
d = svc.my_auctions()
a = [x for x in d["auctions"] if x["auction_id"] == 999][0]
print("row status:", a["status"], "time_left_h:", a["time_left_h"], "seen h ago:", round((now - a["seen_at"]) / 3.6e6),
      "undercut:", a["undercut"])
print("summary active:", d["active"], "undercut:", d["undercut"], "listed_value:", d["listed_value"])
from goldintel import alerts
ends = a["seen_at"] + a["time_left_h"] * 3_600_000
print("alerts.py treats it as ended:", ends < now or now - a["seen_at"] > alerts.MAX_AUCTION_MS)
