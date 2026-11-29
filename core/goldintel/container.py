"""Entry point of the hosted (Docker) image: `python -m goldintel.container serve` (GI-110, decision 10).

The image runs as the unprivileged user 10001 (Dockerfile `USER`). Some hosts mount the data volume owned
by root and tell you to start the container as root to write to it (Railway: RAILWAY_RUN_UID=0). When this
starts as root it makes the data folder belong to 10001 and drops to that user before the server starts,
so the web server itself never runs as root. As 10001 it just starts the server.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

UID = 10001


def _own(path: Path, uid: int) -> None:
    for root, dirs, files in os.walk(path):
        for name in [root, *(os.path.join(root, n) for n in dirs + files)]:
            try:
                st = os.lstat(name)
                if st.st_uid != uid and not os.path.islink(name):
                    os.chown(name, uid, uid)
            except OSError:
                pass


def drop_root(data_dir: Path, uid: int = UID) -> bool:
    """Running as root: hand the data folder to `uid` and become that user. True when privileges dropped."""
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        return False
    if uid <= 0:
        raise SystemExit("GOLDINTEL_UID must be an unprivileged user id (not 0)")
    data_dir.mkdir(parents=True, exist_ok=True)
    _own(data_dir, uid)
    os.setgroups([])
    os.setgid(uid)
    os.setuid(uid)
    os.environ["HOME"] = str(data_dir)
    return True


def main(argv: list[str]) -> int:
    data = Path(os.environ.get("GOLDINTEL_DB", "/data/goldintel.db")).parent
    drop_root(data, int(os.environ.get("GOLDINTEL_UID", UID)))
    os.execv(sys.executable, [sys.executable, "-m", "goldintel.cli", *argv])
    return 1                                     # not reached


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
