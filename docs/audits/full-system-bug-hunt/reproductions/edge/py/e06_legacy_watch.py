"""EDGE: start-mac.command's separate `cli watch` importer (legacy path, importer.watch) on a save that WoW
is still writing / a broken save: the exception leaves the loop and the watcher process ends."""
import subprocess, time, sys
from common import *
from svgen import base, dump
from goldintel.db.repository import SQLiteRepository
p = fresh_db("legacywatch"); SQLiteRepository(p).close()
sv = f"{W}/tmp/legacy_GoldIntel.lua"
full = dump(base())
open(sv, "wb").write(full[: len(full) // 2])          # WoW is half-way through writing it
env = {**os.environ, "PYTHONPATH": "/home/claude/bughunt/src/core", "PYTHONDONTWRITEBYTECODE": "1"}
proc = subprocess.Popen([sys.executable, "-m", "goldintel.cli", "--db", p, "watch", sv, "--interval", "1"],
                        cwd=f"{W}/tmp", env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
time.sleep(2.5)
open(sv, "wb").write(full)                             # WoW finished the file
time.sleep(3)
alive = proc.poll() is None
print("watch process alive after WoW finished writing:", alive, "exit code:", proc.returncode)
if alive: proc.kill()
out = proc.communicate()[0]
print("last output lines:"); print("\n".join(out.strip().splitlines()[-4:]))
r = SQLiteRepository(p); print("imports stored:", r.one("SELECT COUNT(*) n FROM character")["n"], "characters"); r.close()
