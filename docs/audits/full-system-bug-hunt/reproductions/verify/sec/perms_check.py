"""File modes of what the app writes: backup, restore request, addon-data cache, in-game data file, update json."""
import os, sys, stat, json
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel import backup
from goldintel.companion import datafile
db = "/home/claude/bughunt/work/verify/sec/remote.db"
r = backup.create_backup(db, "manual"); print("backup:", r.get("state"), r.get("name"))
d = backup.backup_dir(db)
for f in sorted(d.iterdir()): print(" ", oct(f.stat().st_mode & 0o777), f.name)
print("backup dir", oct(d.stat().st_mode & 0o777))
datafile.save_cache(db, {"a": 1}); p = datafile.cache_path(db); print("cache", oct(p.stat().st_mode & 0o777), p.name)
out = d.parent / "GoldIntelData.lua"; datafile.write(out, {"a": 1}); print("data file", oct(out.stat().st_mode & 0o777))
