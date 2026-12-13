"""Gold Intel."""
import os as _os
import sys as _sys


def _thread_switch_interval() -> float:
    """sqlite3 releases the GIL around every row it reads or writes. With a busy Python thread in the same process
    (a Desk build, demand pairing, a rollup), each of those handovers waits up to the interpreter's switch
    interval, 5 ms by default: a 2,000-row read took seconds and a 130,000-row import minutes, while the same
    statements ran in milliseconds with the app stopped (0.26.x). At 0.1 ms SQLite under contention is ~85x
    faster and busy threads lose nothing measurable. GOLDINTEL_SWITCH_INTERVAL_MS overrides it (0 keeps Python's)."""
    try:
        ms = float(_os.environ.get("GOLDINTEL_SWITCH_INTERVAL_MS", "0.1"))
    except ValueError:
        ms = 0.1
    return ms / 1000.0


if _thread_switch_interval() > 0:
    _sys.setswitchinterval(_thread_switch_interval())
