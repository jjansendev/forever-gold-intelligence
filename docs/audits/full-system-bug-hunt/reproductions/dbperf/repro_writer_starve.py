"""PERF/DB repro: a background job that 'yields' with WRITER.handoff() every slice still keeps every other
BACKGROUND writer waiting for its whole run (handoff serves only higher priorities)."""
import sys, threading, time
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.writer import WriterQueue, BACKGROUND, JOB, USER
W = WriterQueue()
def rollups():
    with W.turn("rollups", BACKGROUND):
        for _ in range(40):              # 40 slices of 0.25 s = 10 s, like refresh_rollups
            time.sleep(0.25); W.handoff()
waits = {}
def other(name, prio):
    t = time.monotonic()
    with W.turn(name, prio): waits[name] = round(time.monotonic() - t, 1)
a = threading.Thread(target=rollups); a.start(); time.sleep(0.3)
ts = [threading.Thread(target=other, args=("blizzard snapshot import (BACKGROUND)", BACKGROUND)),
      ]
for t in ts: t.start()
for t in ts + [a]: t.join()
print(waits)
