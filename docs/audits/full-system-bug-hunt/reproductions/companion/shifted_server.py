"""Run the snapshot's server with the wall clock shifted back so the frozen DB copy's newest scan is ~15 min old.
Scratch harness for the companion bug hunt (not part of src)."""
import os, sys, time
TARGET_MS = int(os.environ.get("GI_FAKE_NOW_MS", "1795761685000"))   # newest scan 1795760785000 + 15 min
_real = time.time
OFF = _real() - TARGET_MS / 1000.0
time.time = lambda: _real() - OFF
time.time_ns = lambda: int((_real() - OFF) * 1e9)
sys.path.insert(0, "/home/claude/bughunt/src/core")
sys.argv = ["goldintel.api.server", *sys.argv[1:]]
from goldintel.api import server
server.main()
