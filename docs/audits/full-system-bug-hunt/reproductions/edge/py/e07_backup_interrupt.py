"""EDGE: backups interrupted (kill -9 during VACUUM INTO) and failing (ENOSPC on a 6 MB tmpfs)."""
import subprocess, sys, time, sqlite3, signal
from common import *
from goldintel import backup
# ---- 1. kill -9 while VACUUM INTO runs: the .partial stays, is never listed nor cleaned, and counts against the disk
p = fresh_db("bk")
c = sqlite3.connect(p); c.execute("CREATE TABLE t(x BLOB)")
c.executemany("INSERT INTO t VALUES (?)", ((os.urandom(4000),) for _ in range(60000))); c.commit(); c.close()
print("db MB:", os.path.getsize(p) // 1_000_000)
code = ("import sys; sys.path.insert(0,'/home/claude/bughunt/src/core'); from goldintel import backup; "
        f"backup.RESERVE_BYTES=0; print(backup.create_backup({p!r}, 'daily'))")
proc = subprocess.Popen([sys.executable, "-c", code], env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
d = backup.backup_dir(p)
for _ in range(400):
    time.sleep(0.01)
    if d.exists() and any(f.name.endswith(".partial") for f in d.iterdir()): break
time.sleep(0.05); proc.send_signal(signal.SIGKILL); proc.wait()
print("after kill -9:", sorted((f.name, f.stat().st_size // 1_000_000) for f in d.iterdir()))
time.sleep(1.2)
r = backup.create_backup(p, "daily", free_bytes=lambda _p: 10**12)
print("next backup:", r["state"], "| files now:", sorted(f.name for f in d.iterdir()))
print("listed backups:", [b["name"] for b in backup.list_backups(p)], "| status() shows partials?", any("partial" in str(x) for x in backup.status(p)["backups"]))
# ---- 2. ENOSPC: rotation deletes the oldest backup before the new copy is written
T = f"{W}/tiny"
os.system(f"umount {T} 2>/dev/null; mount -t tmpfs -o size=6m tmpfs {T}")
q = f"{T}/gi.db"
c = sqlite3.connect(q); c.execute("CREATE TABLE t(x BLOB)")
c.executemany("INSERT INTO t VALUES (?)", ((os.urandom(4000),) for _ in range(500))); c.commit(); c.close()
backup.RESERVE_BYTES = 0                                # a disk whose estimate looks fine
r1 = backup.create_backup(q, "daily", keep=1); time.sleep(1.1); print("ENOSPC test: first backup:", r1["state"], r1.get("name"))
c = sqlite3.connect(q); c.executemany("INSERT INTO t VALUES (?)", ((os.urandom(4000),) for _ in range(250))); c.commit(); c.close()
print("  df:", os.statvfs(T).f_bavail * os.statvfs(T).f_frsize // 1000, "kB free; db kB", os.path.getsize(q) // 1000)
filler = f"{T}/filler"; open(filler, "wb").write(b"\0" * (os.statvfs(T).f_bavail * os.statvfs(T).f_frsize - 600_000))
print("  another program fills the disk; free kB:", os.statvfs(T).f_bavail * os.statvfs(T).f_frsize // 1000)
r2 = backup.create_backup(q, "daily", keep=1, free_bytes=lambda _p: 10**12)   # fault injection: the free-space estimate is wrong (disk filled meanwhile)
print("  second backup:", r2["state"], r2.get("reason"), r2.get("detail", "")[:80])
print("  backups left:", [b["name"] for b in backup.list_backups(q)])
os.system(f"umount {T}")
