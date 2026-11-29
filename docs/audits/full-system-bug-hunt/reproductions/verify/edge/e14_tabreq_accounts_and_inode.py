"""EDGE: (1) tabReq answers ('done') are one list for every WoW account and only the newest 100 are exported;
(2) the per-process 'already migrated' cache is keyed by inode: a database deleted and re-created at the same path
(inode reused on ext4) is used without its schema."""
from common import *
from goldintel.db.repository import SQLiteRepository, now_ms
from goldintel.markets import canonical_market
from goldintel.companion.ingame.auctions import apply_requests, DONE_KEY, DONE_EXPORT
p = fresh_db("tabreq"); repo = SQLiteRepository(p)
m = canonical_market("us", "pvp", "horde"); repo.upsert_market(m); repo.commit()
now = now_ms()
A = [{"k": f"tA{i}", "op": "watch", "id": 1000 + i, "m": m.market_id, "t": now // 1000} for i in range(60)]
B = [{"k": f"tB{i}", "op": "watch", "id": 2000 + i, "m": m.market_id, "t": now // 1000} for i in range(60)]
print("account A save:", apply_requests(repo, A, now)); print("account B save:", apply_requests(repo, B, now + 1000))
exported = [k for k, _ in (repo.get_setting(DONE_KEY) or [])][-DONE_EXPORT:]     # auctions.py:228
print("done keys exported to the game:", len(exported), "| of account A's 60:", sum(k.startswith("tA") for k in exported),
      "| A's requests that stay queued in game:", 60 - sum(k.startswith("tA") for k in exported))
# 300 more requests later (DONE_KEEP): A's old requests, still re-sent by A's game, are applied again
apply_requests(repo, [{"k": f"tC{i}", "op": "unwatch", "id": 1, "m": m.market_id} for i in range(300)], now + 2000)
repo.conn.execute("DELETE FROM watchlist WHERE item_key='1000'"); repo.commit()       # the user removed it in the app since
r = apply_requests(repo, A, now + 3000)
print("A's game re-sends its stale queue after 300 other requests:", r, "| item 1000 back on the watchlist:",
      bool(repo.one("SELECT 1 FROM watchlist WHERE item_key='1000'")))
repo.close()
# (2)
q = fresh_db("inode"); SQLiteRepository(q).close()
ino1 = os.stat(q).st_ino
for suf in ("", "-wal", "-shm"):
    try: os.remove(q + suf)
    except FileNotFoundError: pass
open(q, "wb").close()                       # someone deletes the database; a new empty file appears at the path
print("inode before/after:", ino1, os.stat(q).st_ino)
os.remove(q)
try:
    r2 = SQLiteRepository(q); r2.get_setting("ruleset"); print("re-created DB: schema present")
except Exception as e:
    print("re-created DB in the same process:", type(e).__name__, e)
