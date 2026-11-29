"""The app side of an update (moved from api/server.py and serve(), GI-057): install now (git_update_now),
the install thread the Settings button starts, and the update checker started with the server."""
from __future__ import annotations

import logging
import traceback

from .. import supervisor
from ..db.repository import SQLiteRepository, now_ms
from ..workers import worker_enabled

log = logging.getLogger("goldintel.api")


def git_update_now(repo, db_path: str | None = None, target: str | None = None, *, auto: bool = False) -> dict:
    """Backup, fast-forward to the release (or branch), self-test the new code, update the addon,
    note the result and restart with the new code (appupdate.safe_update; GI-007). Raises
    RuntimeError with a message for the user when it stops; the running version is then unchanged."""
    from .appupdate import restart_in_place, safe_update
    try:
        r = safe_update(db_path or repo.path, target, auto=auto)
    except RuntimeError as e:
        raise RuntimeError("Couldn't update: " + str(e)) from None
    repo.set_setting("app_update_result", {**r, "at": now_ms(), "seen": False})
    repo.set_setting("app_update", {**(repo.get_setting("app_update") or {}), "newer": False, "behind": 0, "current": r["to"]})
    repo.commit()
    log.info("updated %s -> %s; restarting", r["from"], r["to"])
    restart_in_place()
    return r


def _git_update_thread(db_path: str, target: str | None) -> None:
    repo = SQLiteRepository(db_path)
    try:
        git_update_now(repo, db_path, target)
    except RuntimeError as e:
        log.warning("update: %s", e)
    except Exception:  # noqa: BLE001 - shown in Settings via appupdate.PROGRESS
        log.error("update failed\n%s", traceback.format_exc(limit=5))
    finally:
        repo.close()


def start_update_checker(App, db_path: str) -> None:  # noqa: N803 - the App class
    """The update checker (Windows build, or a git checkout on the Mac)."""
    from . import appupdate as _au
    from .appupdate import CHECK_EVERY_S
    if worker_enabled("GOLDINTEL_UPDATE_CHECK") and (
            _au.current_version() or (_au.git_mode() and not _au.git_disabled())):   # Windows build, or a git checkout (Mac)
        upd = supervisor.register("appupdate")

        def save(r, _db=db_path):
            # Called on the update checker's thread: an exception here would end that thread for good
            # (GI-012), so failures are recorded and the next scheduled check tries again.
            upd.run(_save, r, _db)
            upd.wait_s(CHECK_EVERY_S)

        def _save(r, _db):
            repo = SQLiteRepository(_db)
            try:
                repo.set_setting("app_update", {**r, "checked_at": now_ms()})
                repo.commit()
                # Mac: install by itself only if you turned that on, only while the dashboard is idle,
                # and never over files edited by hand (GI-007)
                if (r.get("mode") == "git" and r.get("newer") and not r.get("dirty")
                        and _au.auto_setting(repo)["on"]):
                    if not _au.idle(App.last_request_at) or repo.get_setting("db.compact_requested"):
                        log.info("automatic update waits: the app is in use")
                    else:
                        try:
                            git_update_now(repo, _db, r.get("target"), auto=True)
                        except RuntimeError as e:
                            log.warning("automatic update: %s", e)
            finally:
                repo.close()

        def channel(_db=db_path):
            repo = SQLiteRepository(_db)
            try:
                return _au.channel_setting(repo)
            finally:
                repo.close()
        App.update_checker = _au.UpdateChecker(save, channel_fn=channel)
        App.update_checker.start()
