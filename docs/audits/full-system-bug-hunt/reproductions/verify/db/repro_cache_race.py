"""PERF/concurrency repro: the response cache (an OrderedDict) is reordered by cache hits (_touch ->
move_to_end, outside App._lock) while _store iterates it under the lock: 'mutated during iteration'."""
import sys, threading, time
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.api.server import App
app = App("/nonexistent.db")
for i in range(300): app._store(("k", i), "fp", lambda: {"x": i})
errors, stop = [], time.monotonic() + 8
def hitter():
    i = 0
    while time.monotonic() < stop:
        app._touch(("k", i % 300)); i += 1
def storer():
    i = 1000
    while time.monotonic() < stop:
        try: app._store(("k", i % 300), "fp", lambda: {"x": 1})
        except RuntimeError as e: errors.append(str(e))
        i += 1
ts = [threading.Thread(target=hitter) for _ in range(3)] + [threading.Thread(target=storer)]
for t in ts: t.start()
for t in ts: t.join()
print("RuntimeErrors in _store:", len(errors), (errors[:1] or [""])[0])
