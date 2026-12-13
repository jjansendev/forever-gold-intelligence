"""Normal CPU and disk priority on macOS (0.26.x).

The Mac service was installed with launchd ProcessType=Background. macOS then runs it as a background job:
throttled disk I/O and efficiency cores only. On a multi-GB database that made every query crawl inside the app
(a 2,000-row read in minutes, a snapshot import in minutes) while the same statements ran in milliseconds from
Terminal. The service now asks for normal priority itself at start (children inherit it), so existing installs
are fixed without editing their LaunchAgent; install.command no longer asks for Background either.
Everywhere else this does nothing."""
from __future__ import annotations

import ctypes
import ctypes.util
import logging
import sys

log = logging.getLogger("goldintel.priority")

PRIO_DARWIN_PROCESS = 4      # <sys/resource.h>: darwin background state of a process
IOPOL_TYPE_DISK = 0          # <sys/resource.h>
IOPOL_SCOPE_PROCESS = 0
IOPOL_IMPORTANT = 1          # normal (non-throttled) disk I/O


def normal_priority(platform: str | None = None, libc=None) -> dict | None:
    """Leave macOS background state and throttled disk I/O for this process. None off macOS; else what happened."""
    if (platform or sys.platform) != "darwin":
        return None
    out: dict = {}
    try:
        libc = libc or ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
    except OSError as e:
        return {"error": f"libc: {e}"}
    try:
        out["background_cleared"] = libc.setpriority(PRIO_DARWIN_PROCESS, 0, 0) == 0
    except Exception as e:  # noqa: BLE001 - priority is a nicety, never a reason not to start
        out["background_cleared"] = f"error: {e}"
    try:
        out["io_normal"] = libc.setiopolicy_np(IOPOL_TYPE_DISK, IOPOL_SCOPE_PROCESS, IOPOL_IMPORTANT) == 0
    except Exception as e:  # noqa: BLE001
        out["io_normal"] = f"error: {e}"
    log.info("priority: %s", out)
    return out
