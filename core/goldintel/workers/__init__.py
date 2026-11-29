"""Background workers of the running app (GI-057, P4-07): what `api/server.serve()` starts besides the
HTTP server. Moved out of api/server.py without changing behaviour.

  workers/__init__.py   the on/off switch of every worker (WORKER_SWITCHES, worker_enabled) and the
                        "results changed" hook the workers call so the page cache rebuilds
  workers/start.py      start_workers(): starts every background worker serve() used to start inline
  workers/oneoff.py     one-off jobs at start (index build, variant re-key, demand/flow/hour backfills)
  workers/sync.py       the scheduled Blizzard sync and "run own sync now"
  workers/warmer.py     CacheWarmer: pre-builds the pages the dashboard opened recently

The worker classes that live with their domain (sources/hub.HubWorker, alerts.DealWatcher,
companion/datafile.DataFileWorker, sources/everloot_sync.EverlootWorker, sources/backfill.BackfillWorker,
maintenance.MaintenanceWorker, guides/service.GuideFeedWorker, sources/questdb.QuestDataWorker,
companion/autowatch.AutoWatcher) stay there; workers/start.py starts them.
"""
from __future__ import annotations

import os
from typing import Callable

# Every background worker has a switch (GI-052): set it to 0 in settings.env to turn the worker off.
WORKER_SWITCHES = {
    "GOLDINTEL_WARM": "cache warmer (pre-builds the pages you opened recently)",
    "GOLDINTEL_ALERTS": "deal and undercut alerts",
    "GOLDINTEL_GUIDES_FEED": "guide feed",
    "GOLDINTEL_EVERLOOT": "Everloot drop/vendor sync",
    "GOLDINTEL_QUESTDB": "QuestieDB quest data",
    "GOLDINTEL_HUB_WORKER": "shared data repo",
    "GOLDINTEL_ADDON_DATA": "in-game data file",
    "GOLDINTEL_AHFYI_BACKFILL": "auctionhouse.fyi history backfill",
    "GOLDINTEL_GIT_UPDATES": "app updates (Mac git checkout)",
    "GOLDINTEL_MAINTENANCE": "hourly maintenance (pruning, statistics, daily backup, Compact)",
    "GOLDINTEL_BACKFILLS": "one-off demand / supply-flow / hour-of-day backfills at start",
    "GOLDINTEL_POSTCOMMIT": "post-commit jobs (rollups and calibration after imports; off = inline)",
    "GOLDINTEL_INDEX_BUILD": "one-off (batch_id, auction_ref) index on old databases at start",
    "GOLDINTEL_REKEY_VARIANTS": "one-off move of listings to the canonical variant keys after an update (backup first)",
    "GOLDINTEL_LOCK_WATCHDOG": "log of write transactions held open for long",
    "GOLDINTEL_SYNC": "scheduled Blizzard sync (needs Blizzard keys)",
    "GOLDINTEL_UPDATE_CHECK": "update checks",
}


def worker_enabled(name: str) -> bool:
    return os.environ.get(name, "1") != "0"


# "Results changed": the API registers a function here that drops its page cache (api/server.py bumps
# App._cache_epoch). The workers call cache_changed() after a backfill or sync that changes pages.
CACHE_CHANGED: list[Callable[[], None]] = []


def cache_changed() -> None:
    for fn in CACHE_CHANGED:
        fn()
