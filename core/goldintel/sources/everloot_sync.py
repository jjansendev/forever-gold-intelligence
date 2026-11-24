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
from .community import EVERLOOT_BASE, WORLD_KINDS, _save_attribution, save_world_records
from .http import HttpClient, HttpError, RateLimited

log = logging.getLogger("goldintel.everloot")
SETTING = "everloot_sync"
PAGES_NO_KEY = 20          # of 30 requests/hour, leaving room for other Everloot calls
PAGES_WITH_KEY = 200
REPEAT_AFTER_MS = 24 * 3_600_000


def enabled() -> bool:
    return os.environ.get("GOLDINTEL_EVERLOOT", "1") != "0"


def run_world_sync(db_path: str, *, http: HttpClient | None = None, max_pages: int | None = None,
                   clock: Callable[[], int] = now_ms, force: bool = False) -> dict:
    key = os.environ.get("EVERLOOT_API_KEY")
    http = http or HttpClient(timeout=60, retries=1, max_wait_s=30)
    pages = max_pages or (PAGES_WITH_KEY if key else PAGES_NO_KEY)
    limit = 5000 if key else 500
    repo = SQLiteRepository(db_path)
    try:
        st = repo.get_setting(SETTING) or {}
        if st.get("state") == "complete" and not force and clock() - st.get("finished_at", 0) < REPEAT_AFTER_MS:
            return st
        if st.get("state") not in ("running", "waiting") or force and st.get("state") == "complete":
            st = {"state": "running", "started_at": clock(), "offset": 0, "total": None, "pages": 0,
                  "counts": {"vendor": 0, "npc_sighting": 0, "object_sighting": 0, "map_bounds": 0, "skipped": 0}}
        st.update(state="running", message=None, last_run_at=clock())
        repo.set_setting(SETTING, st)
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        for _ in range(pages):
            doc = http.get_json(f"{EVERLOOT_BASE}/api/corpus/public",
                                {"kinds": WORLD_KINDS, "offset": st["offset"], "limit": limit}, headers)
            if doc.get("unreachable"):
                raise HttpError(503, "everloot corpus unreachable")
            _save_attribution(repo, doc)
            recs = doc.get("records") or []
            save_world_records(repo, recs, st["counts"])
            repo.commit()
            st["offset"] += len(recs)
            st["pages"] += 1
            st["total"] = doc.get("total", st.get("total"))
            if not recs or not doc.get("next"):
                st.update(state="complete", finished_at=clock())
                break
            repo.set_setting(SETTING, st)
        else:
            st["state"] = "waiting"          # page budget for this hour used; continues next run
            st["message"] = "continues next hour (Everloot allows 30 requests/hour without a key)"
    except RateLimited as e:
        st.update(state="waiting", message=f"Everloot rate limit reached; retrying in about {int(e.retry_after_s // 60) + 1} min")
    except (HttpError, OSError, ValueError) as e:
        st.update(state="waiting", message=f"Everloot unavailable ({e}); retrying next hour")
    finally:
        repo.set_setting(SETTING, st)
        repo.close()
    return st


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
        def loop() -> None:
            self._wake.wait(self.first_delay_s)
            while True:
                self._wake.clear()
                force, self._force = self._force, False
                with self._lock:
                    try:
                        st = run_world_sync(self.db_path, force=force)
                        log.info("everloot world sync: %s offset %s/%s", st.get("state"), st.get("offset"), st.get("total"))
                    except Exception as e:  # noqa: BLE001 - never kill the server
                        log.error("everloot world sync failed: %s", e)
                self._wake.wait(self.every_s)

        t = threading.Thread(target=loop, name="goldintel-everloot", daemon=True)
        t.start()
        return t
