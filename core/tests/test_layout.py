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


def test_seeds_live_in_db_seeds_and_keep_their_old_names(tmp_path):
    """The built-in rows come from db/seeds.py (migrate() no longer imports events / world_maps); the
    old names still reach the same data and functions."""
    from goldintel import events, world_maps
    from goldintel.db import seeds
    from goldintel.db.app_repo import PROFESSIONS
    from goldintel.db.repository import SQLiteRepository
    assert events.BUILT_IN is seeds.BUILT_IN_EVENTS and events.seed is seeds.seed_events
    assert world_maps.CLASSIC_MAPS is seeds.CLASSIC_MAPS and world_maps.seed is seeds.seed_maps
    db = str(tmp_path / "s.db")
    r = SQLiteRepository(db)
    assert {x["map_id"] for x in r.query("SELECT map_id FROM map_name")} >= set(seeds.CLASSIC_MAPS)
    assert {x["profession_id"] for x in r.query("SELECT profession_id FROM profession")} == {p[0] for p in PROFESSIONS}
    keys = {e["key"] for e in seeds.BUILT_IN_EVENTS}
    assert {x["key"] for x in r.query("SELECT key FROM content_event WHERE key IS NOT NULL")} == keys
    r.conn.execute("DELETE FROM content_event WHERE key=?", (seeds.BUILT_IN_EVENTS[0]["key"],))
    r.commit()
    r.close()
    from goldintel.db import repository
    repository._MIGRATED.clear()                       # a new start: the read-first seeds put it back
    r = SQLiteRepository(db)
    assert {x["key"] for x in r.query("SELECT key FROM content_event WHERE key IS NOT NULL")} == keys
    r.close()
