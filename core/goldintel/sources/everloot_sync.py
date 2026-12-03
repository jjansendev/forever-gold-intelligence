"""Background sync of Everloot's public world data: mob and node positions, vendor prices, map extents.

Everloot (CC BY-SA 4.0) is player-contributed. Without an API key its corpus feed allows
30 requests per hour per IP (500 records per page), so the sync is resumable: each hourly run
reads up to PAGES_NO_KEY pages from where the last one stopped, and a full pass restarts once a
day. With a free key (EVERLOOT_API_KEY in settings.env) the limit is 2,000 requests/hour and
5,000 records per page, so a pass finishes much sooner.
"""
from __future__ import annotations

import logging
import os
import threading
from typing import Callable

from ..db.repository import SQLiteRepository, now_ms
from .community import (EVERLOOT_BASE, WORLD_KINDS, _save_attribution, save_disenchant_bands, save_drop_rates,
                        save_world_records)
from .http import HttpClient, HttpError, RateLimited

log = logging.getLogger("goldintel.everloot")
SETTING = "everloot_sync"
PAGES_NO_KEY = 20          # of 30 requests/hour, leaving room for other Everloot calls
PAGES_WITH_KEY = 200
REPEAT_AFTER_MS = 24 * 3_600_000


def enabled() -> bool:
    return os.environ.get("GOLDINTEL_EVERLOOT", "1") != "0"


FEEDS = {
    # name: (setting key, path, extra params, list key)
    "world": (SETTING, "/api/corpus/public", {"kinds": WORLD_KINDS}, "records"),
    "drops": ("everloot_drops", "/api/rollups/drops", {}, "rates"),
}


def _new_state(clock) -> dict:
    return {"state": "running", "started_at": clock(), "offset": 0, "total": None, "pages": 0,
            "counts": {"vendor": 0, "npc_sighting": 0, "object_sighting": 0, "map_bounds": 0, "skipped": 0, "rates": 0}}


def run_feed(db_path: str, feed: str, *, http: HttpClient | None = None, max_pages: int | None = None,
             clock: Callable[[], int] = now_ms, force: bool = False) -> dict:
    setting, path, extra, list_key = FEEDS[feed]
    key = os.environ.get("EVERLOOT_API_KEY")
    http = http or HttpClient(timeout=60, retries=1, max_wait_s=30)
    pages = max_pages or (PAGES_WITH_KEY if key else PAGES_NO_KEY)
    limit = 5000 if key else 500
    repo = SQLiteRepository(db_path)
    st = repo.get_setting(setting) or {}
    try:
        if st.get("state") == "complete" and not force and clock() - st.get("finished_at", 0) < REPEAT_AFTER_MS:
            return st
        if st.get("state") not in ("running", "waiting") or (force and st.get("state") == "complete"):
            st = _new_state(clock)
        st.update(state="running", message=None, last_run_at=clock())
        repo.set_setting(setting, st)
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        for _ in range(pages):
            doc = http.get_json(f"{EVERLOOT_BASE}{path}", {**extra, "offset": st["offset"], "limit": limit}, headers)
            if doc.get("unreachable"):
                raise HttpError(503, "everloot unreachable")
            _save_attribution(repo, doc)
            recs = doc.get(list_key) or []
            if feed == "world":
                save_world_records(repo, recs, st["counts"])
            else:
                st["counts"]["rates"] = st["counts"].get("rates", 0) + save_drop_rates(repo, recs)
            repo.commit()
            st["offset"] += len(recs)
            st["pages"] += 1
            st["total"] = doc.get("total", st.get("total"))
            if not recs or not doc.get("next"):
                st.update(state="complete", finished_at=clock())
                break
            repo.set_setting(setting, st)
        else:
            st["state"] = "waiting"          # page budget for this hour used; continues next run
            st["message"] = "continues next hour (Everloot allows 30 requests/hour without a key)"
    except RateLimited as e:
        st.update(state="waiting", message=f"Everloot rate limit reached; retrying in about {int(e.retry_after_s // 60) + 1} min")
    except (HttpError, OSError, ValueError) as e:
        # a plain message for the Routes page; the raw error (proxy text, URL errors) kept apart (TAB-APPC-018)
        st.update(state="waiting", message="Everloot unreachable right now; retrying next hour", error=str(e)[:300])
    finally:
        repo.set_setting(setting, st)
        repo.close()
    return st


def run_world_sync(db_path: str, **kw) -> dict:
    return run_feed(db_path, "world", **kw)


def run_disenchant(db_path: str, *, http: HttpClient | None = None, clock: Callable[[], int] = now_ms,
                   force: bool = False) -> dict:
    """Disenchant bands: one request, refreshed daily."""
    repo = SQLiteRepository(db_path)
    st = repo.get_setting("everloot_disenchant") or {}
    try:
        if not force and st.get("state") == "complete" and clock() - st.get("finished_at", 0) < REPEAT_AFTER_MS:
            return st
        key = os.environ.get("EVERLOOT_API_KEY")
        http = http or HttpClient(timeout=60, retries=1, max_wait_s=30)
        doc = http.get_json(f"{EVERLOOT_BASE}/api/rollups/disenchant", None,
                            {"Authorization": f"Bearer {key}"} if key else {})
        st = {"state": "complete", "finished_at": clock(), "bands": save_disenchant_bands(repo, doc),
              "data_as_of": doc.get("dataAsOf")}
    except RateLimited as e:
        st.update(state="waiting", message=f"rate limited; retrying in about {int(e.retry_after_s // 60) + 1} min")
    except (HttpError, OSError, ValueError) as e:
        st.update(state="waiting", message="Everloot unreachable right now; retrying later", error=str(e)[:300])
    finally:
        repo.set_setting("everloot_disenchant", st)
        repo.close()
    return st


def run_everloot(db_path: str, *, force: bool = False, **kw) -> dict:
    """One hourly cycle within the request budget: disenchant bands (daily, 1 request), positions,
    then drop rates."""
    key = os.environ.get("EVERLOOT_API_KEY")
    total = (PAGES_WITH_KEY if key else PAGES_NO_KEY) - 1
    de = run_disenchant(db_path, force=force, **{k: v for k, v in kw.items() if k in ("http", "clock")})
    world = run_feed(db_path, "world", max_pages=total * 3 // 5, force=force, **kw)
    drops = run_feed(db_path, "drops", max_pages=total - total * 3 // 5, force=force, **kw)
    return {"world": world, "drops": drops, "disenchant": de}


class EverlootWorker:
    def __init__(self, db_path: str, every_s: float = 3600, first_delay_s: float = 45) -> None:
        self.db_path, self.every_s, self.first_delay_s = db_path, every_s, first_delay_s
        self._wake = threading.Event()
        self._force = False
        self._lock = threading.Lock()

    def trigger(self) -> None:
        self._force = True
        self._wake.set()

    def start(self) -> threading.Thread:
        from .. import supervisor

        def once(force: bool) -> None:
            with self._lock:
                r = run_everloot(self.db_path, force=force)
            log.info("everloot sync: world %s %s/%s, drops %s %s/%s",
                     r["world"].get("state"), r["world"].get("offset"), r["world"].get("total"),
                     r["drops"].get("state"), r["drops"].get("offset"), r["drops"].get("total"))

        def loop(w: "supervisor.Worker") -> None:
            self._wake.wait(self.first_delay_s)
            while True:
                self._wake.clear()
                force, self._force = self._force, False
                w.run(once, force)                        # never kills the server; failures back off
                w.sleep(self.every_s, self._wake)

        return supervisor.spawn("everloot", loop)
