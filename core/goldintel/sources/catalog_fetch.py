"""Recipe-database download off the request path (GI-053 / APP-006).

The Profession Planner needs `recipe_catalog`. When it is missing, the page used to download it
inside the GET (30 s and an empty plan while offline). Now the request starts one background
download (single-flight per database file) and answers at once with "downloading…"; the planner
page is rebuilt when the catalogue arrives (its sha is part of the page cache fingerprint).

Offline first run (P3-08): the app ships a snapshot of the data repo's recipes.json.gz
(goldintel/data/recipes.json.gz, provenance in recipes.meta.json). When the recipe database is
missing, the background job imports that snapshot first (about 0.3 s, no network), and the
request waits a moment for it, so the planner works at once even offline. The regular data-repo
sync later replaces it with the current file (its sha differs from `hub.recipes_sha`, which the
snapshot never sets). GOLDINTEL_BUNDLED_RECIPES=0 turns the snapshot off.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import logging
import os
import threading
from importlib import resources
from typing import Callable

from ..db.repository import SQLiteRepository, now_ms

log = logging.getLogger("goldintel.catalog")

_RUNNING: dict[str, threading.Event] = {}  # db path -> set when its background job ends
_LOCK = threading.Lock()
ON_DONE: list[Callable[[], None]] = []       # e.g. the server bumps its page-cache epoch
RETRY_MS = 10 * 60_000                       # same throttle as ensure_recipe_catalog


# the bundled snapshot; tests point this elsewhere (or at None: no snapshot)
BUNDLED: tuple[str, str] | None = ("data/recipes.json.gz", "data/recipes.meta.json")


def bundled_meta() -> dict | None:
    """The bundled snapshot's provenance (build, sha256, generated_at...), or None without one."""
    if BUNDLED is None or os.environ.get("GOLDINTEL_BUNDLED_RECIPES", "1") == "0":
        return None
    try:
        meta = json.loads(resources.files("goldintel").joinpath(BUNDLED[1]).read_text(encoding="utf-8"))
        return meta if isinstance(meta, dict) and meta.get("sha256") else None
    except (OSError, ValueError):
        return None


def import_bundled(repo, now=now_ms) -> str | None:
    """Import the bundled recipe snapshot when the recipe database is empty. Returns an error
    message, or None when the catalogue is there afterwards. Checked against its sha256 and
    validated like a downloaded file (all or nothing)."""
    from .hub import import_recipe_catalog
    if repo.one("SELECT 1 FROM recipe_catalog LIMIT 1"):
        return None
    meta = bundled_meta()
    if meta is None:
        return "no bundled recipe database"
    try:
        raw = gzip.decompress(resources.files("goldintel").joinpath(BUNDLED[0]).read_bytes())
        if hashlib.sha256(raw).hexdigest() != meta["sha256"]:
            raise ValueError("bundled recipe database: checksum mismatch")
        n = import_recipe_catalog(repo, json.loads(raw))
        repo.set_setting("recipes.bundled", {"imported_at": now(), "sha256": meta["sha256"], "build": meta.get("build"),
                                             "generated_at": meta.get("generated_at"), "recipes": n})
        repo.commit()
        log.info("recipe database: imported the bundled snapshot (build %s, %s recipes)", meta.get("build"), n)
        return None
    except Exception as e:  # noqa: BLE001 - the download is tried next
        log.warning("bundled recipe database not imported: %s", e)
        return f"bundled recipe database not imported: {e}"


def downloading(db_path: str) -> bool:
    with _LOCK:
        return db_path in _RUNNING


def wait(db_path: str, timeout: float) -> bool:
    """Wait up to `timeout` s for the background job on db_path; True when none is running."""
    with _LOCK:
        ev = _RUNNING.get(db_path)
    return True if ev is None else ev.wait(timeout)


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
    if now() - (last.get("at") or 0) < RETRY_MS and not bundled_meta():   # the snapshot needs no network
        return last.get("error"), False
    with _LOCK:
        if path in _RUNNING:
            return None, True
        ev = _RUNNING[path] = threading.Event()

    def run() -> None:
        try:
            r = SQLiteRepository(path)
            try:
                # the bundled snapshot first (local, under a second); the download only without one
                err = import_bundled(r, now=now) if bundled_meta() else "no bundled recipe database"
                if err:
                    err = ensure_recipe_catalog(r, now=now)
            finally:
                r.close()
            if err:
                log.warning("recipe database: %s", err)
            else:
                log.info("recipe database ready")
        except Exception as e:  # noqa: BLE001 - the planner says so; retried on the next visit
            log.warning("recipe database download failed: %s", e)
        finally:
            with _LOCK:
                _RUNNING.pop(path, None)
            ev.set()
            for fn in list(ON_DONE):
                try:
                    fn()
                except Exception as exc:  # noqa: BLE001
                    log.warning("recipe catalog: a done-callback failed: %s", exc)

    threading.Thread(target=run, name="goldintel-recipes-download", daemon=True).start()
    return None, True
