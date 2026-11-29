"""Graceful stop on SIGTERM (GI-106): launchd's `kickstart -k`, `kill`, a service manager.

The signal stops the server from accepting new requests; requests already being answered and the
write that holds the writer turn (an import, a rollup slice, a user save) get up to GRACE_S seconds to
finish; then the process exits. Anything still unfinished rolls back cleanly (SQLite WAL; imports are
one transaction, GI-011). `taskkill /F` on Windows can't be caught and is unchanged.
"""
from __future__ import annotations

import logging
import signal
import threading
import time

log = logging.getLogger("goldintel.shutdown")
GRACE_S = 20.0


def drain(srv=None, grace_s: float = GRACE_S, *, writer=None, sleep=time.sleep, clock=time.monotonic) -> dict:
    """Wait until no request is being answered and nobody holds a write turn, or `grace_s` passed.
    {"waited_s", "requests", "writer"} (what was still busy at the end; 0 / None = all done)."""
    if writer is None:
        from .writer import WRITER as writer
    from . import backup
    t0 = clock()
    while True:
        busy_req = getattr(srv, "active", 0) if srv is not None else 0
        holder = writer.status().get("holder")
        bk = backup.busy()
        if (not busy_req and not holder and not bk) or clock() - t0 >= grace_s:
            out = {"waited_s": round(clock() - t0, 2), "requests": busy_req, "writer": holder}
            if bk:      # GB-009: a backup still running is stopped cleanly (its partial copy removed)
                out["backup"] = backup.wait_or_abort(0.0, sleep=sleep)["state"]
            return out
        sleep(0.1)


def install(srv, *, grace_s: float = GRACE_S, sig=signal.SIGTERM) -> bool:
    """On `sig`: stop accepting (srv.shutdown, from a helper thread: serve_forever runs on this one).
    The caller drains and closes after serve_forever returns. False when signals can't be set here
    (not the main thread)."""
    fired = threading.Event()

    def on_signal(signum, frame) -> None:
        if fired.is_set():
            return
        fired.set()
        log.info("signal %s: finishing work in progress (up to %.0f s), then stopping", signum, grace_s)
        threading.Thread(target=srv.shutdown, name="goldintel-stop", daemon=True).start()
    try:
        signal.signal(sig, on_signal)
    except (ValueError, OSError, AttributeError):          # not the main thread / platform without it
        return False
    srv.stop_requested = fired
    return True
