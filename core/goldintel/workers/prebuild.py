"""The background pre-build after new data (perf pass 2, 2026-12-11).

After a scan or import has landed and settled, the cache warmer (workers/warmer.py) calls `due()` and, when a house's
kept results are not current, `run()` (in a separate low-priority process when the app runs one, else on the
warmer's thread, yielding to requests). For each house it builds, once:

  * the Opportunities board build (services/opportunities.current_build): the board AND the rows Best actions ranks,
    stored together with one `build_id`;
  * the heavy page builders the dashboard's first pages need (SPECS: Flipping, the movers lists of Overview and
    the briefing, Crafting, Neutral ⇄ Faction), kept in services/prebuilt.py.

So the first visit to Overview, Flipping or Opportunities after a scan (or after a restart, or after the memo's 15
minutes) reads a kept result instead of building for seconds. A kept result is served only while it is current
(services/prebuilt.py); otherwise the page builds as before.

Rules: never blocks an import (it runs after the data settled, on the warmer, never on the import's thread); one
build at a time (_RUN_LOCK in a process; the warmer runs one child at a time); every write is one short background
write turn (writer.background), behind your own saves. A result that is only older than an hour (no new data) is
rebuilt only when the dashboard was used recently (refresh_expired), so an idle app does not rebuild every hour.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

log = logging.getLogger("goldintel.prebuild")

MAX_MARKETS = 3                     # the default house and the houses scanned in the last 12 h, at most this many
CHILD_TIMEOUT_S = 900.0
_RUN_LOCK = threading.Lock()
LAST: dict[str, Any] = {}           # the last run's report (shown by the warmer's log)


def specs(svc, market_id: str) -> list[tuple[str, dict]]:
    """(Services method, bound arguments) of every kept call for one house: what Overview, Flipping, the briefing
    and the board ask for with their default settings (the same arguments, so the memo key and the kept key match)."""
    from ..flipping.engine import saved_strategy
    from ..services import bound_args
    out = [("flips", bound_args("flips", market_id, "balanced")),
           ("search_items", bound_args("search_items", market_id, limit=200)),      # Overview's movers
           ("search_items", bound_args("search_items", market_id, limit=300)),      # the briefing
           ("crafting", bound_args("crafting", market_id)),
           ("cross_ah", bound_args("cross_ah", market_id)),
           ("farming", bound_args("farming", market_id))]                         # Overview's best farm
    st = saved_strategy(svc.repo)
    if st != "balanced":
        out.insert(1, ("flips", bound_args("flips", market_id, st)))              # the board's and the briefing's
    return out


def markets(svc, now: int) -> list[str]:
    """The default house, then the (non-provisional) houses with an own scan in the last 12 h, newest first."""
    from ..market.history import NEWEST_SCAN_MAX_MS
    out: list[str] = []
    m = svc.default_market()
    if m:
        out.append(m)
    for r in svc.repo.query("""SELECT b.market_id, MAX(b.observed_at) t FROM ingest_batch b JOIN market k USING (market_id)
                               WHERE b.source!='ahfyi' AND k.provisional=0 AND b.observed_at>=?
                               GROUP BY b.market_id ORDER BY t DESC""", (now - NEWEST_SCAN_MAX_MS,)):
        if r["market_id"] not in out:
            out.append(r["market_id"])
    return out[:MAX_MARKETS]


def _board_state(svc, market_id: str, key, stamp, now: int, scan) -> str:
    from ..services import opportunities as opp
    try:
        r = svc.repo.one("""SELECT built_at, data_key, json_extract(body, '$.build_id') bid,
                                   json_extract(body, '$.input_stamp') st, json_type(body, '$._full') f
                            FROM opportunity_snapshot WHERE market_id=?""", (market_id,))
    except Exception:  # noqa: BLE001
        return "missing"
    if not r or r["f"] != "object" or not r["bid"]:
        return "missing"
    got = {"built_at": r["built_at"], "data_key": json.loads(r["data_key"] or "null"), "_full": {}, "build_id": r["bid"],
           "input_stamp": r["st"]}
    if got["data_key"] != key or r["st"] != stamp:
        return "changed"
    return "current" if opp._full_current(got, key, stamp, now, scan) else "expired"


def state(svc, market_id: str, now: int) -> dict[str, str]:
    """{"board" | "<name> <args>": "current" | "expired" | "changed" | "missing"} for one house."""
    from ..services import opportunities as opp
    from ..services import prebuilt
    key, stamp = opp.data_key(svc.repo), prebuilt.input_stamp(svc.repo)
    scan = opp._newest_scans(svc.repo, [market_id])[market_id]
    out = {"board": _board_state(svc, market_id, key, stamp, now, scan)}
    for name, args in specs(svc, market_id):
        m = prebuilt.meta(svc.repo, name, args)
        if not m:
            st = "missing"
        elif m.get("stamp") != stamp or json.loads(json.dumps(m.get("data_key"))) != json.loads(json.dumps(key)):
            st = "changed"
        else:
            st = "current" if prebuilt.window_ok(m["built_at"], now, scan) else "expired"
        out[f"{name} {json.dumps(args, sort_keys=True)}"] = st
    return out


def _todo(st: dict[str, str], refresh_expired: bool) -> bool:
    return any(v in ("missing", "changed") or (v == "expired" and refresh_expired) for v in st.values())


def due(svc, *, refresh_expired: bool = True, now: int | None = None) -> list[str]:
    """The houses whose kept results need a build now (the pre-build runs from the cache warmer: GOLDINTEL_WARM=0 turns
    both off)."""
    now = int(now if now is not None else svc.clock())
    return [m for m in markets(svc, now) if _todo(state(svc, m, now), refresh_expired)]


def run(svc, market_ids: list[str] | None = None, *, refresh_expired: bool = True, now: int | None = None,
        fusion: list[tuple[str, int]] | None = None) -> dict:
    """Build and keep what is not current for each house (all of `markets()` when none are given). One run at a time:
    a second caller gets {"busy": True} at once. Returns a report: per house, what was built and how long it took.
    `fusion`: (market, days) of the sales-rate fusion SHADOW runs to build and keep too (services/fusion_shadow.py;
    report["fusion"]); they change no live number."""
    if not _RUN_LOCK.acquire(blocking=False):
        return {"busy": True}
    from .. import writer
    from ..services import opportunities as opp
    from ..services import prebuilt
    prebuilt.LOCAL.off = True                    # build from the data, never from an older kept result
    report: dict[str, Any] = {"houses": {}}
    try:
        now = int(now if now is not None else svc.clock())
        for m in (market_ids if market_ids is not None else markets(svc, now)):
            st = state(svc, m, now)
            if not _todo(st, refresh_expired):
                report["houses"][m] = {"skipped": "current"}
                continue
            t0 = time.monotonic()
            key, stamp = opp.data_key(svc.repo), prebuilt.input_stamp(svc.repo)
            kept_board = opp.current_build(svc, m, now, store=True)       # built unless current (or stored meanwhile)
            build_id = kept_board.get("build_id")
            kept: list[str] = []
            for name, args in specs(svc, m):
                if st.get(f"{name} {json.dumps(args, sort_keys=True)}") == "current":
                    continue
                result = getattr(svc, name)(**args)
                with writer.background("prebuild", conn=svc.repo.conn):
                    if prebuilt.save(svc.repo, name, args, result, data_key=key, stamp=stamp, built_at=now,
                                     build_id=build_id):
                        kept.append(name)
            report["houses"][m] = {"build_id": build_id, "kept": kept, "s": round(time.monotonic() - t0, 2)}
        if fusion:
            from ..services import fusion_shadow
            report["fusion"] = fusion_shadow.build_many(svc.repo, [(m, int(d)) for m, d in fusion], now)
    finally:
        prebuilt.LOCAL.off = False
        _RUN_LOCK.release()
    LAST.clear()
    LAST.update(report, at=int(time.time() * 1000))
    return report


def run_child(db_path: str, market_ids: list[str], *, refresh_expired: bool = True,
              timeout_s: float = CHILD_TIMEOUT_S, fusion: list[tuple[str, int]] | None = None) -> dict:
    """run() in a separate Python process at a lower CPU priority (as api/warmproc.py builds pages): the server keeps
    its interpreter lock. Waits for it (the warmer runs one at a time). With no house but fusion runs, only those."""
    core = str(Path(__file__).resolve().parents[2])
    env = {**os.environ, "PYTHONPATH": core + os.pathsep + os.environ.get("PYTHONPATH", "")}
    args = [sys.executable, "-c", "import sys; from goldintel.workers.prebuild import main; main(sys.argv[1:])",
            db_path, *(["--expired"] if refresh_expired else []),
            *(["--no-houses"] if fusion and not market_ids else []),
            *[f"--fusion={m}@{int(d)}" for m, d in (fusion or [])], *market_ids]
    p = subprocess.run(args, capture_output=True, timeout=timeout_s, cwd=core, env=env,
                       preexec_fn=(lambda: os.nice(10)) if os.name == "posix" else None)
    if p.returncode != 0:
        raise RuntimeError(f"pre-build process failed ({p.returncode}): {p.stderr.decode(errors='replace')[-300:]}")
    lines = [x for x in p.stdout.decode(errors="replace").splitlines() if x.strip()]
    out = json.loads(lines[-1]) if lines else {}
    LAST.clear()
    LAST.update(out, at=int(time.time() * 1000))
    return out


def main(argv: list[str]) -> None:
    """The child: python -c '...main(sys.argv[1:])' <db> [--expired] [--no-houses] [--fusion=<market>@<days> ...]
    [house ...]. Prints its report as one JSON line."""
    from .. import services
    from ..db.repository import SQLiteRepository
    services.MEMO_ENABLED[0] = True              # the board's build and the kept calls share one Flipping build
    db, rest = argv[0], argv[1:]
    expired = "--expired" in rest
    fusion = [(x[9:].rpartition("@")[0], int(x[9:].rpartition("@")[2])) for x in rest if x.startswith("--fusion=")]
    houses = [x for x in rest if not x.startswith("--")] or ([] if "--no-houses" in rest else None)
    repo = SQLiteRepository(db)
    try:
        out = run(services.Services(repo), houses, refresh_expired=expired, fusion=fusion or None)
    finally:
        repo.close()
    sys.stdout.write(json.dumps(out, default=str) + "\n")
    sys.stdout.flush()
