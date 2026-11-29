"""Package layout after the incremental decomposition (GI-057, P4-07): moved modules keep working under
the names callers outside the package use."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_appupdate_alias_is_the_moved_module():
    """goldintel.appupdate (named by a process still running the previous version after `git pull`, and by
    older launchers) is the same module object as goldintel.update.appupdate: one set of settings, and a
    patch of either name reaches the code."""
    import goldintel.appupdate as old
    from goldintel.update import appupdate as new
    assert old is new
    from goldintel import appupdate as via_package
    assert via_package is new
    assert new.REPO_ROOT == ROOT and (new.REPO_ROOT / "addon" / "GoldIntel" / "GoldIntel.toc").exists()
