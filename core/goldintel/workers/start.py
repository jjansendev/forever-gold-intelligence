"""Start every background worker of the running app (moved from api/server.serve(), GI-057).

start_workers(app, db_path, watch) does, in the same order, what serve() did inline after the HTTP
server was built: the scheduled sync, the history backfill, the lock watchdog, the post-commit jobs,
the one-off jobs, maintenance, the update checker, the cache warmer, alerts, guide feed, Everloot,
QuestieDB, the shared data repo, the SavedVariables watcher and the in-game data file. The running
workers are kept on the App class (App.hub_worker, App.datafile_worker, ...), where the handlers find them.
"""
from __future__ import annotations

import logging
import os
import threading
from typing import TYPE_CHECKING

from ..writer import JOBS
from . import oneoff, sync, worker_enabled

if TYPE_CHECKING:
    from ..api.server import App

log = logging.getLogger("goldintel.api")


def start_workers(app: "App", db_path: str, watch: bool = False) -> None:
    App = type(app)                                     # noqa: N806 - the workers live on the App class
    sync.start_background_sync(db_path)
    from ..sources.backfill import BackfillWorker, enabled as backfill_enabled
    if backfill_enabled():
        App.backfill_worker = BackfillWorker(db_path)
        App.backfill_worker.start()
    from ..maintenance import MaintenanceWorker
    from ..db.repository import start_lock_watchdog
    if worker_enabled("GOLDINTEL_LOCK_WATCHDOG"):
        start_lock_watchdog(log)
    from .. import services as _services
    _services.MEMO_ENABLED[0] = True
    if worker_enabled("GOLDINTEL_POSTCOMMIT"):
        # rollups, calibration and house matching after an import run here, not on the import's thread
        def _results_changed(_name: str) -> None:
            App._cache_epoch += 1
            _services.bump_settings_epoch()
        JOBS.on_done.append(_results_changed)
        JOBS.start(db_path)
    if worker_enabled("GOLDINTEL_INDEX_BUILD"):
        threading.Thread(target=oneoff._batch_ref_index, args=(db_path,), name="goldintel-obsindex", daemon=True).start()
    if worker_enabled("GOLDINTEL_REKEY_VARIANTS"):
        threading.Thread(target=oneoff._rekey_variants, args=(db_path,), name="goldintel-rekey", daemon=True).start()
    if worker_enabled("GOLDINTEL_MAINTENANCE"):
        App.maintenance_worker = MaintenanceWorker(db_path)
        App.maintenance_worker.start()
    if worker_enabled("GOLDINTEL_BACKFILLS"):
        threading.Thread(target=oneoff._demand_backfill, args=(db_path,), name="goldintel-demand", daemon=True).start()
    _start_update_checker(App, db_path)
    if worker_enabled("GOLDINTEL_WARM"):
        from ..api import warmproc
        from .warmer import CacheWarmer
        if warmproc.enabled():
            app.warm_process = warmproc.WarmProcess(db_path)
        app.warmer = CacheWarmer(app)
        app.warmer.start()
    if os.environ.get("GOLDINTEL_ALERTS", "1") != "0":
        from ..alerts import DealWatcher
        DealWatcher(db_path).start()
    from ..guides.service import GuideFeedWorker, enabled as guides_enabled
    if guides_enabled():
        App.guide_worker = GuideFeedWorker(db_path)
        App.guide_worker.start()
    from ..sources.everloot_sync import EverlootWorker, enabled as everloot_enabled
    if everloot_enabled():
        App.everloot_worker = EverlootWorker(db_path)
        App.everloot_worker.start()
    if os.environ.get("GOLDINTEL_QUESTDB", "1") != "0":
        from ..sources.questdb import QuestDataWorker
        App.quest_worker = QuestDataWorker(db_path)
        App.quest_worker.start()
    if os.environ.get("GOLDINTEL_HUB_WORKER", "1") != "0":
        from ..sources.hub import HubWorker
        App.hub_worker = HubWorker(db_path)
        App.hub_worker.start()
    if watch:
        from ..companion.autowatch import AutoWatcher
        w = AutoWatcher(db_path, os.environ.get("GOLDINTEL_SV") or None, os.environ.get("GOLDINTEL_WOW_DIR") or None)
        w.start()
        App.autowatcher = w
        log.info("watching %s", w.path() or "(no WoW folder found yet)")
    if os.environ.get("GOLDINTEL_ADDON_DATA", "1") != "0":
        from ..companion.autowatch import find_saved_variables
        from ..companion.datafile import DataFileWorker
        sv = lambda: os.environ.get("GOLDINTEL_SV") or find_saved_variables(os.environ.get("GOLDINTEL_WOW_DIR") or None)  # noqa: E731
        App.datafile_worker = DataFileWorker(db_path, sv)
        App.datafile_worker.start()
        if App.autowatcher is not None:
            # GB-147: after an import the game gets the ack, receipt and request answers at once (a quick
            # write of the user state); the prices follow with the next full build (triggered here)
            dw = App.datafile_worker
            App.autowatcher.on_import = lambda _rep: (dw.write_soon(), dw.trigger())


def _start_update_checker(App, db_path: str) -> None:  # noqa: N803 - the App class
    """The update checker (Windows build, or a git checkout on the Mac)."""
    from ..api.server import git_update_now
    from ..db.repository import SQLiteRepository, now_ms
    from .. import supervisor
    from .. import appupdate as _au
    from ..appupdate import CHECK_EVERY_S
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
