"""Background workers after the computer sleeps (2026-12-01).

macOS pauses the clock that `Event.wait`/`time.sleep` measure while the Mac sleeps, so a worker waiting an
hour before it slept went on waiting its whole hour after waking, while the dashboard (wall clock) showed it
"overdue (may be stuck)" — for up to a day for the daily ones. Worker.sleep waits in short slices against
the wall clock, so an overdue cycle runs within SLICE_S of waking."""
from __future__ import annotations

import threading
import time

import pytest

from goldintel import supervisor

pytestmark = pytest.mark.perf    # waits on real (short) timers


def test_sleep_returns_soon_after_the_wall_clock_passes_due(monkeypatch):
    clock = {"t": 1_000_000.0}
    monkeypatch.setattr(supervisor, "_now", lambda: clock["t"])
    monkeypatch.setattr(supervisor, "SLICE_S", 0.05)
    w = supervisor.Worker("sleep-wake-test")
    done = threading.Event()
    out = {}

    def go():
        out["woke"] = w.sleep(3600.0)          # an hourly worker goes to sleep
        done.set()

    t = threading.Thread(target=go, daemon=True)
    t.start()
    time.sleep(0.2)
    assert not done.is_set(), "still waiting: the hour hasn't passed"
    clock["t"] += 20 * 3600.0                   # the Mac slept 20 hours: wall clock jumps
    assert done.wait(2.0), "an overdue cycle runs within a slice of waking"
    assert out["woke"] is False
    w.run(lambda: None)                         # the loop's next cycle, as each worker loop does
    assert w.state(clock["t"]) == "ok"


def test_sleep_wakes_early_on_its_event(monkeypatch):
    monkeypatch.setattr(supervisor, "SLICE_S", 0.05)
    w = supervisor.Worker("sleep-event-test")
    ev = threading.Event()
    threading.Timer(0.1, ev.set).start()
    t0 = time.monotonic()
    assert w.sleep(3600.0, ev) is True
    assert time.monotonic() - t0 < 2.0


def test_every_worker_loop_sleeps_through_worker_sleep():
    """No worker waits on a bare Event.wait/time.sleep of its whole interval any more."""
    import pathlib
    import re
    root = pathlib.Path(supervisor.__file__).parent
    bad = []
    for p in root.rglob("*.py"):
        src = p.read_text(encoding="utf-8")
        for m in re.finditer(r"(?:\.wait|time\.sleep)\(\s*\w+\.wait_s\(", src):
            bad.append(f"{p.name}:{src[:m.start()].count(chr(10)) + 1}")
    assert not bad, bad
