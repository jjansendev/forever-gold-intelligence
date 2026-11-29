"""DB repro: the lock watchdog reports a connection that is WAITING for the write lock as the one HOLDING it."""
import sys, os, threading, time, tempfile, sqlite3
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.db import repository as R
d = tempfile.mkdtemp(dir=os.path.dirname(os.path.abspath(__file__)))
p = os.path.join(d, "w.db")
R.SQLiteRepository(p).close()
holder = sqlite3.connect(p, timeout=60)
holder.execute("BEGIN IMMEDIATE")                       # the real culprit: a plain connection holding the write lock
holder.execute("INSERT INTO user_setting VALUES ('culprit','1')")
def go():
    victim = R.SQLiteRepository(p)
    victim.conn.execute("PRAGMA busy_timeout = 4000")
    try: victim.set_setting("victim", 1); print("victim wrote")
    except sqlite3.OperationalError as e: print("victim failed:", e)
t = threading.Thread(target=go, name='victim-thread'); t.start()
time.sleep(2.5)
print("lock_holders(min_s=2) while the victim only WAITS:", R.lock_holders(min_s=2))
t.join(); holder.rollback()
