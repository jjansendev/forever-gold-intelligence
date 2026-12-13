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
    from ..db import health as _dbhealth
    _services.MEMO_ENABLED[0] = True
    # maintenance's weekly integrity check runs only while serving, when the dashboard is unused (D7)
    _dbhealth.set_idle_hook(App.quiet_for)
    if worker_enabled("GOLDINTEL_POSTCOMMIT"):
        # rollups, calibration and house matching after an import run here, not on the import's thread
        def _results_changed(_name: str) -> None:
            App._cache_epoch += 1
            _services.bump_settings_epoch()
        JOBS.on_done.append(_results_changed)
        # a big import leaves a big write-ahead log: fold it into the database once the import's jobs ran (D1)
        def _fold_wal(_name: str) -> None:
            _dbhealth.checkpoint_after_import(db_path)
        JOBS.on_done.append(_fold_wal)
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
    from ..update.runner import start_update_checker
    start_update_checker(App, db_path)
    if worker_enabled("GOLDINTEL_WARM"):
        from ..api import warmproc
        from .warmer import CacheWarmer
        if warmproc.enabled():
            app.warm_process = warmproc.WarmProcess(db_path)
        app.warmer = CacheWarmer(app)
        app.warmer.start()
    from ..services import fusion_shadow
    # the Scorecard's sales-rate fusion (shadow) runs: on the warmer's pre-build, else on a thread of their own
    fusion_shadow.KICK[:] = [app.warmer.poke if app.warmer is not None else fusion_shadow.ThreadBuilder(db_path).kick]
    if worker_enabled("GOLDINTEL_ALERTS"):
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
    if worker_enabled("GOLDINTEL_QUESTDB"):
        from ..sources.questdb import QuestDataWorker
        App.quest_worker = QuestDataWorker(db_path)
        App.quest_worker.start()
    if worker_enabled("GOLDINTEL_HUB_WORKER"):
        from ..sources.hub import HubWorker
        App.hub_worker = HubWorker(db_path)
        App.hub_worker.start()
    if worker_enabled("GOLDINTEL_SHARED_SALES"):
        from ..sources.shared_sales import SharedSalesWorker
        App.shared_sales_worker = SharedSalesWorker(db_path)
        App.shared_sales_worker.start()
    if worker_enabled("GOLDINTEL_EXTERNAL_SALES"):
        # third-party sales (sources/external_sales.py): makes no request while both sources are off (the default)
        from ..sources.external_sales import ExternalSalesWorker
        from . import umbral_import
        umbral_import.install()
        from ..sources import forever_ah
        forever_ah.install()                       # Forever AH, a second source: its hourly sync (opt-in)
        from . import foreverah_import
        foreverah_import.install()                 # market.source = "foreverah": the price import                    # market.source = "umbral": the price import (sources/umbral_market.py)
        App.external_sales_worker = ExternalSalesWorker(db_path)
        App.external_sales_worker.start()
    if watch:
        from ..companion.autowatch import AutoWatcher
        w = AutoWatcher(db_path, os.environ.get("GOLDINTEL_SV") or None, os.environ.get("GOLDINTEL_WOW_DIR") or None)
        w.start()
        App.autowatcher = w
        log.info("watching %s", w.path() or "(no WoW folder found yet)")
    if worker_enabled("GOLDINTEL_ADDON_DATA"):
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
    if App.autowatcher is not None and App.shared_sales_worker is not None:
        # a new addon scan may be in a gap between Blizzard updates: offer it to the collector now
        prev, ssw = App.autowatcher.on_import, App.shared_sales_worker

        def _on_import(rep, prev=prev, ssw=ssw):
            if prev is not None:
                prev(rep)
            if getattr(rep, "scans_imported", 0):
                ssw.trigger(sales=False)
        App.autowatcher.on_import = _on_import

