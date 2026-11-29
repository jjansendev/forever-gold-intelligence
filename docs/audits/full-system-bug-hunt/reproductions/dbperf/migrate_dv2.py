import sys, time, logging, tracemalloc
sys.path.insert(0, "/home/claude/bughunt/src/core")
logging.basicConfig(level=logging.INFO)
from goldintel import backup
calls=[]
orig=backup.create_backup
def fake(path, reason="manual", **kw):
    calls.append(reason); return {"state":"skipped","reason":"bench: no copy"}
backup.create_backup=fake
from goldintel.db.repository import SQLiteRepository
t=time.time()
r=SQLiteRepository(sys.argv[1])
print("open+migrate", round(time.time()-t,1),"s; backup attempts:",calls)
print("versions", r.conn.execute("select * from schema_migrations").fetchall())
print("user_version", r.conn.execute("pragma user_version").fetchone()[0], "current?", r.schema_is_current())
t=time.time(); r2=SQLiteRepository(sys.argv[1]); print("second open same process", round(time.time()-t,3))
