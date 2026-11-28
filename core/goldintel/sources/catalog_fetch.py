"""Recipe-database download off the request path (GI-053 / APP-006).

The Profession Planner needs `recipe_catalog`. When it is missing, the page used to download it
inside the GET (30 s and an empty plan while offline). Now the request starts one background
download (single-flight per database file) and answers at once with "downloading…"; the planner
page is rebuilt when the catalogue arrives (its sha is part of the page cache fingerprint).
"""
from __future__ import annotations

import logging
import threading
from typing import Callable

from ..db.repository import SQLiteRepository, now_ms

log = logging.getLogger("goldintel.catalog")

_RUNNING: set[str] = set()
_LOCK = threading.Lock()
ON_DONE: list[Callable[[], None]] = []       # e.g. the server bumps its page-cache epoch
RETRY_MS = 10 * 60_000                       # same throttle as ensure_recipe_catalog


def downloading(db_path: str) -> bool:
    with _LOCK:
        return db_path in _RUNNING


def request_recipe_catalog(repo, now=now_ms) -> tuple[str | None, bool]:
    """Make sure the recipe database is on its way. Returns (error, downloading):
    - (None, False): it's there;
    - (msg, False): the last try (under 10 minutes ago) failed with msg; tried again later;
    - (None, True): a background download is running (started now or earlier).
    In-memory databases (tests, tools) download in line: a thread can't share them."""
    from .hub import ensure_recipe_catalog
    if repo.one("SELECT 1 FROM recipe_catalog LIMIT 1"):
        return None, False
    path = str(getattr(repo, "path", ":memory:"))
    if path == ":memory:":
        return ensure_recipe_catalog(repo, now=now), False
    if downloading(path):
        return None, True
    last = repo.get_setting("hub.recipes_try") or {}
    if now() - (last.get("at") or 0) < RETRY_MS:
        return last.get("error"), False
    with _LOCK:
        if path in _RUNNING:
            return None, True
        _RUNNING.add(path)

    def run() -> None:
        try:
            r = SQLiteRepository(path)
            try:
                err = ensure_recipe_catalog(r, now=now)
            finally:
                r.close()
            if err:
                log.warning("recipe database: %s", err)
            else:
                log.info("recipe database downloaded")
        except Exception as e:  # noqa: BLE001 - the planner says so; retried on the next visit
            log.warning("recipe database download failed: %s", e)
        finally:
            with _LOCK:
                _RUNNING.discard(path)
            for fn in list(ON_DONE):
                try:
                    fn()
                except Exception:  # noqa: BLE001
                    pass

    threading.Thread(target=run, name="goldintel-recipes-download", daemon=True).start()
    return None, True
