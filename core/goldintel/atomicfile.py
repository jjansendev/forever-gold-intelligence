"""Swap a finished temp file in under its real name, on Windows too.

On macOS/Linux `os.replace` is an atomic rename that never fails because someone has the target open.
On Windows it is MoveFileEx(REPLACE_EXISTING), which fails with "access denied" / "sharing violation"
(PermissionError) for the moment another process or thread has the target open without delete
sharing (the game or the addon loader reading GoldIntelData.lua, a virus scanner, the browser
reading the launch page) or is swapping in its own copy at the same instant. Those holds are brief:
`replace` retries for up to about two seconds before giving up with the original error. Elsewhere
it is exactly `os.replace`.
"""
from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable

WIN_TRIES = 25                       # 5 ms doubling to 100 ms: about 2 s in all


def replace(src, dst, *, windows: bool | None = None, sleep: Callable[[float], None] = time.sleep) -> None:
    if not (sys.platform == "win32" if windows is None else windows):
        os.replace(src, dst)
        return
    delay = 0.005
    for i in range(WIN_TRIES):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == WIN_TRIES - 1:
                raise
            sleep(delay)
            delay = min(delay * 2, 0.1)
