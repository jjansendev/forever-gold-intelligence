"""The one version number (GI-083).

The single source is the addon's TOC line ``## Version: X.Y.Z`` (addon/GoldIntel/GoldIntel.toc): WoW
needs it there anyway, and the file ships in the Mac checkout and the Windows bundle alike. Everything
else derives from it or is checked against it by ``tools/check_version.py`` (and core/tests/test_version.py):

  * the addon's ``ns.VERSION`` in Core.lua         (checked; ``--write`` syncs it)
  * core/pyproject.toml ``version``               (checked; ``--write`` syncs it)
  * the server's ``Server:`` header and /api/version, the HTTP User-Agent   (read here at run time)
  * the Mac app's CFBundleShortVersionString      (macos/install.command reads the TOC)
  * Windows release numbers                       (windows/release_decide.sh starts from the TOC; a patch
    release of the Windows app without an addon change is X.Y.Z+1, and GOLDINTEL_APP_VERSION carries it)

To release a new version change the TOC line, run ``python3 tools/check_version.py --write``, commit.
"""
from __future__ import annotations

import os
import re
import sys
from functools import lru_cache
from pathlib import Path

ADDON = "GoldIntel"
_TOC_RE = re.compile(r"^## Version:\s*(\S+)", re.M)


def _roots() -> list[Path]:
    out = [Path(__file__).resolve().parents[2]]                 # repo root (core/goldintel/version.py)
    meipass = getattr(sys, "_MEIPASS", None)                     # the Windows (PyInstaller) bundle
    if meipass:
        out.insert(0, Path(meipass))
    return out


def toc_path(root: Path | None = None) -> Path | None:
    for r in ([root] if root is not None else _roots()):
        p = r / "addon" / ADDON / f"{ADDON}.toc"
        if p.is_file():
            return p
    return None


def read_toc_version(root: Path | None = None) -> str | None:
    p = toc_path(root)
    if p is None:
        return None
    try:
        m = _TOC_RE.search(p.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    return m.group(1).strip() if m else None


@lru_cache(maxsize=1)
def addon_version() -> str:
    return read_toc_version() or "0.0.0"


def app_version() -> str:
    """What this program is: the Windows build's stamped release number, else the addon (TOC) version."""
    return os.environ.get("GOLDINTEL_APP_VERSION") or addon_version()


def server_header() -> str:
    return f"GoldIntel/{app_version()}"


def user_agent() -> str:
    return f"ForeverGoldIntel/{app_version()} (personal use; contact: local)"
