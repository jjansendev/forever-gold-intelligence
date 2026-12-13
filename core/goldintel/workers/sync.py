"""The scheduled Blizzard sync (moved from api/server.py, GI-057): one cycle (sync_once), the own-houses
sync while the shared data repo delivers (own_sync_once), "run own sync now" (one at a time, GB-120)
and the hourly loop (start_background_sync)."""
from __future__ import annotations

import logging
import os
import threading

from .. import supervisor
from ..db.repository import SQLiteRepository, now_ms
from ..services import Services
from . import cache_changed, worker_enabled

log = logging.getLogger("goldintel.api")


def sync_once(db_path: str, client=None, now=now_ms) -> dict:
    """One scheduled cycle: Blizzard auctions -> rollups -> alerts. Errors are logged, never raised."""
    from ..flipping.engine import check_alerts
    from ..sources.blizzard import BlizzardClient, sync_auctions
    repo = None
    try:
        repo = SQLiteRepository(db_path)        # inside the try: a busy database must not escape (GI-012)
        from ..sources import umbral_market
        from ..sources import forever_ah
        if forever_ah.mode_on(repo):
            # market.source = "foreverah": Forever AH is the only price source, with no fallback (the owner's choice)
            out = {"skipped": "market prices come from Forever AH (market.source = foreverah)", "at": now()}
            repo.set_setting("last_scheduled_sync", out)
            return out
        dv = umbral_market.delivery(repo, now())
        if dv["delivering"]:
            # market.source = "umbral" and Umbral is delivering: no Blizzard snapshots (sources/umbral_market.py)
            out = {"skipped": "market prices come from Umbral Market (market.source = umbral)", "at": now()}
            repo.set_setting("last_scheduled_sync", out)
            return out
        if dv["on"]:
            log.warning("scheduled sync: %s", dv["why"])
        from ..sources.hub import hub_is_fresh
        if hub_is_fresh(repo, now()) and (client is None or own_sync_enabled(repo)):
            # the shared repo is delivering: fetch only your own houses, and only those it left behind
            out = own_sync_once(repo, client, now)
            repo.set_setting("last_scheduled_sync", {**out, "at": out.get("at") or now()} if isinstance(out, dict) else out)
            return out
        svc = Services(repo, now)
        client = client or BlizzardClient(os.environ.get("GOLDINTEL_REGION", "us"))
        res = sync_auctions(repo, client, repo.get_setting("ruleset", "pvp"))
        from ..sources.house_match import match_houses
        match_houses(repo, now())
        rolled = svc.refresh_rollups(batch_ids=[r.batch_id for *_, r in res if r.batch_id])
        from ..maintenance import prune
        prune(repo, now())
        try:
            from ..market.calibration import refresh as calibrate
            calibrate(repo, now())
        except Exception as e:  # noqa: BLE001
            log.warning("demand calibration: %s", e)
        from .. import alerts
        if alerts.ARRIVAL_HOOKS:                 # deals and undercuts on the new snapshots, right away
            fired = alerts.evaluate_now(repo, "Blizzard sync")
        else:
            fired = check_alerts(repo, svc.h, now())
        out = {"batches": len(res), "accepted": sum(r.accepted for *_, r in res), "rollups": rolled,
               "alerts_fired": len(fired), "at": now()}
        repo.set_setting("last_scheduled_sync", out)
        return out
    except Exception as e:  # noqa: BLE001 - a failed cycle must not kill the server
        log.error("scheduled sync failed: %s", e)
        try:
            if repo is not None:
                repo.set_setting("last_scheduled_sync", {"error": str(e), "at": now()})
        except Exception as exc:  # noqa: BLE001
            log.warning("couldn't record the failed scheduled sync: %s", exc)
        return {"error": str(e)}
    finally:
        if repo is not None:
            repo.close()


def own_sync_enabled(repo) -> bool:
    from ..sources.own_sync import enabled
    return enabled(repo)


def own_sync_once(repo, client, now) -> dict:
    """While the data repo is current overall: download your own houses (sources/own_sync.py) whose
    newest snapshot is over 75 min old, then the usual rollups / prune / alerts / calibration."""
    from ..flipping.engine import check_alerts
    from ..sources import own_sync
    t = now()
    skipped = {"skipped": "the shared data repo is delivering the same Blizzard data", "at": t}
    if not own_sync.enabled(repo):
        return skipped
    keys = client is not None or own_sync.has_keys()
    plan = own_sync.decide(repo, t, keys=keys)
    if not keys or not plan["due"]:
        out = {**skipped, "own_houses": plan}
        repo.set_setting("own_sync.last", {"at": t, "state": plan["state"], "fetched": [], "plan": plan})
        return out
    from ..sources.blizzard import BlizzardClient
    client = client or BlizzardClient(os.environ.get("GOLDINTEL_REGION", "us"))
    r = own_sync.sync_own_houses(repo, client, t)
    svc = Services(repo, now)
    rolled = svc.refresh_rollups(batch_ids=r["batch_ids"]) if r["batch_ids"] else 0
    if r["batch_ids"]:
        from ..maintenance import prune
        prune(repo, t)
        check_alerts(repo, svc.h, t)
        try:
            from ..market.calibration import refresh as calibrate
            calibrate(repo, t)
        except Exception as e:  # noqa: BLE001
            log.warning("demand calibration: %s", e)
        cache_changed()
    state = "error" if r["errors"] and not r["batch_ids"] else "ok"
    repo.set_setting("own_sync.last", {"at": t, "state": state, "fetched": r["fetched"], "accepted": r["accepted"],
                                       "batches": len(r["batch_ids"]), "errors": r["errors"], "plan": r["plan"]})
    return {"own_houses": r["plan"], "fetched": r["fetched"], "batches": len(r["batch_ids"]),
            "accepted": r["accepted"], "rollups": rolled, "errors": r["errors"], "at": t}


_sync_thread: threading.Thread | None = None
_OWN_SYNC_NOW = threading.Lock()                # "Run own sync now": held while that run lasts (GB-120)


def _start_own_sync_now(db_path: str) -> bool:
    """Start one "run now" sync unless one is still running. True if started."""
    if not _OWN_SYNC_NOW.acquire(blocking=False):
        return False

    def run() -> None:
        try:
            sync_once(db_path)
        finally:
            _OWN_SYNC_NOW.release()
    try:
        threading.Thread(target=run, name="goldintel-own-sync", daemon=True).start()
    except Exception:
        _OWN_SYNC_NOW.release()
        raise
    return True


def sync_running() -> bool:
    """Whether the scheduled sync loop was started (Settings -> own sync shows it)."""
    return _sync_thread is not None


def start_background_sync(db_path: str) -> threading.Thread | None:
    """Hourly Blizzard sync whenever Blizzard credentials are present (GOLDINTEL_SYNC_MINUTES,
    minimum 15, changes the interval). Starts at most once; safe to call again after keys are saved."""
    global _sync_thread
    if _sync_thread is not None:
        return _sync_thread
    if not (os.environ.get("BLIZZARD_CLIENT_ID") and os.environ.get("BLIZZARD_CLIENT_SECRET")):
        return None
    if not worker_enabled("GOLDINTEL_SYNC"):
        return None
    interval = max(15.0, float(os.environ.get("GOLDINTEL_SYNC_MINUTES") or 60)) * 60

    def loop(w):
        while True:
            # sync_once never raises: its {"error": …} counts as a failed cycle (backs off)
            ok, r = w.run(sync_once, db_path, check=lambda r: (r or {}).get("error"))
            log.info("scheduled sync: %s", r)
            w.sleep(interval)

    _sync_thread = supervisor.spawn("sync", loop)
    return _sync_thread
