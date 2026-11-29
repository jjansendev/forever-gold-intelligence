import sys,time
sys.path.insert(0, "/home/claude/bughunt/src/core")
t=time.time()
from goldintel.db.repository import SQLiteRepository
t1=time.time(); r=SQLiteRepository(sys.argv[1]); print("import",round(t1-t,2),"fresh-process open", round(time.time()-t1,3), "current", r.schema_is_current())
