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

from typing import Callable

# The switches live in config.py (one place for configuration); re-exported here for the workers.
from ..config import WORKER_SWITCHES, worker_enabled  # noqa: E402,F401

# "Results changed": the API registers a function here that drops its page cache (api/server.py bumps
# App._cache_epoch). The workers call cache_changed() after a backfill or sync that changes pages.
CACHE_CHANGED: list[Callable[[], None]] = []


def cache_changed() -> None:
    for fn in CACHE_CHANGED:
        fn()
