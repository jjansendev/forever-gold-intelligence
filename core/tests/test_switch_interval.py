"""0.26.x: Gold Intel sets a short thread switch interval, so SQLite reads and writes aren't starved by busy threads."""
import os
import sqlite3
import subprocess
import sys
import threading
import time

import pytest

import goldintel


def test_importing_goldintel_sets_a_short_switch_interval():
    assert sys.getswitchinterval() <= 0.0001 + 1e-9


def test_the_setting_can_be_changed_or_turned_off():
    code = "import sys, goldintel; print(sys.getswitchinterval())"
    env = {**os.environ, "GOLDINTEL_SWITCH_INTERVAL_MS": "0"}
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, cwd=os.path.dirname(
        os.path.dirname(goldintel.__file__)), check=True).stdout
    assert abs(float(out) - 0.005) < 1e-9
    env["GOLDINTEL_SWITCH_INTERVAL_MS"] = "0.5"
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, cwd=os.path.dirname(
        os.path.dirname(goldintel.__file__)), check=True).stdout
    assert abs(float(out) - 0.0005) < 1e-9


@pytest.mark.perf
def test_a_busy_thread_no_longer_starves_sqlite():
    stop = threading.Event()

    def burn():
        x = 0
        while not stop.is_set():
            x += 1
    th = threading.Thread(target=burn, daemon=True)
    th.start()
    try:
        c = sqlite3.connect(":memory:")
        c.execute("CREATE TABLE t (a, b)")
        t = time.time()
        c.executemany("INSERT INTO t VALUES (?, ?)", [(i, i) for i in range(5000)])
        c.execute("SELECT * FROM t").fetchall()
        assert time.time() - t < 3.0          # ~25 s at Python's default 5 ms interval on two cores
    finally:
        stop.set()
        th.join()
