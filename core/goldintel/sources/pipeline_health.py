"""Pipeline health: is the shared data repo delivering, and has this app imported what it publishes?

`health(repo, now)` is read-only and makes no network request. It reads what the last sync recorded
(sources/hub.py):

  hub.last            outcome of the last sync cycle (ok / error, when)
  hub.manifest_check  was the last manifest valid (format, validation failure, or not downloaded)
  hub.manifest_state  what the last valid manifest listed: every snapshot and history day per house,
                      each with whether this app imported it, plus the data repo's own fetch health
                      (manifest `health`, format 1.1+)
  hub.import_state    what the last sync did: imported / skipped (and why) / failed (and why)
  hub.failures        bounded list of files that failed (checksum, truncated, bad values, ...) and
                      whether they recovered
  ingest_batch        the app's own record of imported snapshots (newest per house and scope)
  xsales.*            third-party sales downloads (sources/external_sales.py): the `external_sales` block,
                      reported apart; it never changes the data repo's status

Rules the report keeps (CLAUDE.md, data integrity):
  * Unknown is never zero and never healthy. A value the manifest or the app has no record of is None
    and named in `unknown`; "healthy" needs every check to have an answer and pass.
  * Only houses this app imports count towards the status (HouseFilter's rule); the others are listed.
  * Thresholds are stated in the output (`thresholds`), with where each comes from:
      hourly publishing            the data repo's workflow (an assumption about its schedule)
      demand pairs up to 12 h      market/lifecycle.MAX_GAP_MS (verified: the classifier's own limit)
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from ..db.repository import SQLiteRepository
from ..market import lifecycle
from . import hub

H = 3_600_000
DAY = 86_400_000
WINDOW_MS = 24 * H
# Snapshots are expected hourly (Blizzard refreshes a house about once an hour and the data repo
# fetches hourly); a gap up to FULL_GAP_MS still counts as hourly (late runs, slow refreshes).
FULL_GAP_MS = 2 * H
STALE_MS = 3 * H                 # no publish for this long: stale (hourly publishing + slack)
DEAD_MS = 24 * H                 # no publish for a day: every kept snapshot has expired
SYNC_STALE_MS = 2 * H            # the app checks at least every 15 min; no successful check for 2 h
FINALIZE_SLACK_MS = 5 * H        # the repo finishes a day ~3 h after it ends, on its next run
DAY_SNAPSHOTS = 48               # a full day in a history file: 24 hourly snapshots x 2 scopes
LIST_MAX = 30                    # every list in the report is bounded
SCOPES = ("items", "commodities")
RANK = {"off": 0, "healthy": 1, "unknown": 2, "degraded": 3, "failing": 4}


def lifecycle_sha256() -> str | None:
    """sha256 of this app's demand classifier (line endings normalised), to compare with the data
    repo's (manifest pipeline.lifecycle_sha256): both must classify with the same rules."""
    try:
        return hashlib.sha256(Path(lifecycle.__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    except OSError:
        return None


def _market_of(repo: SQLiteRepository, region: str, house_id: int) -> dict | None:
    """The market a house's data is stored under, without creating anything (hub.house_market would)."""
    rows = repo.query("""SELECT a.market_id, a.verified, m.provisional FROM market_alias a
                         JOIN market m ON m.market_id=a.market_id
                         WHERE a.source='blizzard' AND a.external_id=? ORDER BY a.verified DESC LIMIT 1""",
                      (f"{region}:house:{house_id}",))
    return rows[0] if rows else None


def _gaps(times: list[int], start: int, end: int) -> tuple[int | None, int]:
    """Largest gap (ms) in [start, end] given snapshot times, and the hours of the window that have
    one. No snapshot in the window: (None, 0), the gap is the whole window or more: unknown size."""
    inside = sorted(t for t in times if start <= t <= end)
    if not inside:
        return None, 0
    edges = [start] + inside + [end]
    return max(b - a for a, b in zip(edges, edges[1:])), len({(t - start) // H for t in inside})


def _coverage(largest: int | None, n: int) -> str:
    if n == 0 or largest is None:
        return "none"
    if largest <= FULL_GAP_MS:
        return "hourly"
    if largest <= lifecycle.MAX_GAP_MS:
        return "gaps"
    return "broken"              # a gap longer than the demand classifier pairs across


def _worse(a: str, b: str) -> str:
    return a if RANK[a] >= RANK[b] else b


def health(repo: SQLiteRepository, now: int) -> dict:
    cfg = hub.hub_settings(repo)
    out: dict = {"status": "unknown", "reasons": [], "unknown": [], "checked_at": now,
                 "repo": cfg["repo"] or None, "enabled": cfg["enabled"],
                 "thresholds": {"expected_snapshot_every_ms": H, "hourly_gap_max_ms": FULL_GAP_MS,
                                "demand_pair_gap_max_ms": lifecycle.MAX_GAP_MS, "stale_after_ms": STALE_MS,
                                "dead_after_ms": DEAD_MS, "window_ms": WINDOW_MS,
                                "basis": "hourly publishing is the data repo workflow's schedule (assumed); "
                                         "the 12 h demand limit is market/lifecycle.MAX_GAP_MS (verified)"}}
    try:
        # third-party sales downloads (sources/external_sales.py; opt-in): their own block, never part of the data
        # repo's status (a turned-off source is "off", never "healthy")
        from .external_sales import health_section
        out["external_sales"] = health_section(repo, now)
    except Exception as xs_err:  # noqa: BLE001 - a report must never fail on an optional block
        out["external_sales"] = {"status": "unknown", "reasons": [f"unreadable: {str(xs_err)[:120]}"]}
    only_source = False                                # Forever AH mode: the data repo never stands in
    try:
        from . import forever_ah, umbral_market
        only_source = forever_ah.mode_on(repo)
        dv = forever_ah.delivery(repo, now) if only_source else umbral_market.delivery(repo, now)
        out["umbral_delivery"] = dv                    # (the active price source's delivery, either provider)
        out["price_source_delivery"] = dv
    except Exception:  # noqa: BLE001 - optional block
        dv = {"on": False}
    if not cfg["enabled"]:
        out.update(status="off", reasons=["the shared data repo is turned off in Settings"])
        if dv.get("on") and not dv.get("delivering"):
            out["status"] = "failing"
            out["reasons"].insert(0, dv["why"])
        return out
    if dv.get("on") and (only_source or dv.get("delivering")):
        # the sync skips the data repo now (hub.sync_hub, the same rule): its age and old failures say nothing
        # about the prices in use
        source = "Forever AH" if only_source else "Umbral Market"
        out.update(status="off", reasons=[f"the shared data repo is not in use: market prices come from {source}"
                                          + ("" if only_source else "; it takes over if Umbral stops delivering")])
        if not dv.get("delivering"):
            out["status"] = "failing"
            out["reasons"].insert(0, dv["why"])
        return out

    status = "healthy"
    reasons: list[str] = out["reasons"]
    unknown: list[str] = out["unknown"]

    def flag(level: str, why: str) -> None:
        nonlocal status
        status = _worse(status, level)
        if len(reasons) < LIST_MAX:
            reasons.append(why)

    if dv.get("on") and not dv.get("delivering"):
        flag("failing", dv["why"])

    # ── last sync ────────────────────────────────────────────────────────────
    last = repo.get_setting("hub.last") or {}
    last = last if isinstance(last, dict) else {}
    sync: dict = {"state": last.get("state") or "never", "at": last.get("at"),
            "age_ms": now - last["at"] if isinstance(last.get("at"), int) else None,
            "error": (str(last.get("error"))[:300] if last.get("error") else None)}
    out["sync"] = sync
    if sync["state"] == "never":
        flag("unknown", "the data repo has not been checked yet")
        unknown.append("sync")
    elif sync["state"] == "error":
        flag("failing", f"the last check of the data repo failed: {sync['error']}")
    elif sync["age_ms"] is not None and sync["age_ms"] > SYNC_STALE_MS:
        flag("degraded", "the data repo was last checked more than 2 hours ago (is the app's sync running?)")

    # ── manifest validation ─────────────────────────────────────────────────
    chk = repo.get_setting("hub.manifest_check")
    st = repo.get_setting("hub.manifest_state")
    st = st if isinstance(st, dict) else None
    man: dict = {"validation": "unknown", "reason": None, "checked_at": None, "format": None, "format_minor": None,
                 "supported_formats": list(hub.hv.SUPPORTED_FORMATS), "generated_at": None, "read_at": None,
                 "attribution_present": None, "keep_hours": None, "history_days": None}
    if isinstance(chk, dict):
        man.update(checked_at=chk.get("at"), format=chk.get("format"), format_minor=chk.get("format_minor"))
        if chk.get("ok"):
            man["validation"] = "valid"
        elif chk.get("kind") in ("download", "http", "network"):
            man["validation"] = "not_downloaded"
            man["reason"] = str(chk.get("reason") or "")[:300]
        else:
            man["validation"] = "unsupported_format" if chk.get("kind") == "unsupported_format" else "rejected"
            man["reason"] = str(chk.get("reason") or "")[:300]
            flag("failing", f"the data repo's manifest was refused ({man['reason']}); nothing is imported from it")
    else:
        unknown.append("manifest.validation")
        if sync["state"] != "never":
            flag("unknown", "no record of the last manifest check (data from before this report existed; the next sync fills it)")
    if st:
        man.update(generated_at=st.get("generated_at"), read_at=st.get("read_at"), keep_hours=st.get("keep_hours"),
                   history_days=st.get("history_days"), attribution_present=bool(st.get("attribution")))
        if man["format"] is None:
            man["format"], man["format_minor"] = st.get("format"), st.get("format_minor")
        if not st.get("attribution"):
            flag("degraded", "the manifest carries no Blizzard attribution text")
    out["manifest"] = man
    if not st:
        unknown.append("manifest.contents")
        flag("unknown", "no valid manifest has been read yet: coverage, history and freshness are unknown")
        out.update(status=status, freshness={"state": "unknown", "manifest_age_ms": None, "newest_snapshot_at": None,
                                             "newest_snapshot_age_ms": None},
                   integrity=_integrity(repo), parity=_parity(None))
        out["import"] = _import_state(repo)
        out["recovery"] = _recovery(out["integrity"], sync)
        return out

    region = st.get("region") or "us"
    snaps: dict = st.get("snapshots") or {}
    hist: dict = st.get("history") or {}
    names: dict = st.get("house_names") or {}
    declared = st.get("houses_declared")
    house_ids = sorted({int(k) for k in list(snaps) + list(hist) + list(names)} | set(declared or []))
    all_houses = bool(repo.get_setting("hub.all_houses", False))
    known = bool(repo.one("SELECT 1 FROM market WHERE provisional=0 LIMIT 1"))

    # ── freshness ───────────────────────────────────────────────────────────
    gen = st.get("generated_at") if isinstance(st.get("generated_at"), int) else None
    newest = max((x[0] for sc in snaps.values() for lst in sc.values() for x in lst), default=None)
    fresh = {"manifest_age_ms": now - gen if gen is not None else None, "newest_snapshot_at": newest,
             "newest_snapshot_age_ms": now - newest if newest is not None else None, "state": "unknown"}
    if gen is None:
        unknown.append("freshness.manifest_age")
        flag("unknown", "the manifest does not say when it was generated")
    elif now - gen > DEAD_MS:
        fresh["state"] = "dead"
        flag("failing", f"the data repo last published {(now - gen) // H} h ago: every snapshot it kept has expired")
    elif now - gen > STALE_MS:
        fresh["state"] = "stale"
        flag("degraded", f"the data repo last published {(now - gen) // H} h ago (expected hourly)")
    else:
        fresh["state"] = "fresh"
    out["freshness"] = fresh

    # ── the data repo's own fetch health (manifest `health`, format 1.1+) ───
    rh = st.get("health") if isinstance(st.get("health"), dict) else None
    by_scope = {(e["house_id"], e["scope"]): e for e in (rh or {}).get("scopes") or []}
    fetch = {"source": "manifest health section" if rh else "derived from the snapshot list",
             "status": (rh or {}).get("status"), "checked_at": (rh or {}).get("checked_at"),
             "last_success_at": (rh or {}).get("last_success_at"),
             "consecutive_failed_runs": (rh or {}).get("consecutive_failed_runs"),
             "index": (rh or {}).get("index"), "history": (rh or {}).get("history"),
             "problem": st.get("health_problem"), "repo_errors": st.get("repo_errors")}
    if not rh:
        # format 1.0 manifests: the last fetch that brought a NEW snapshot is known (fetched_at); how
        # often fetching failed since, and why, is not
        unknown.append("fetch.consecutive_failures")
        unknown.append("fetch.last_error")
        if st.get("health_problem"):
            flag("degraded", f"the data repo's health section could not be read ({st['health_problem']})")
    else:
        if rh.get("status") == "failed":
            flag("failing", f"the data repo's last {rh.get('consecutive_failed_runs') or '?'} fetch run(s) got nothing from Blizzard")
        if rh.get("history") not in (None, "ok"):
            flag("degraded", f"the data repo could not update its daily history ({rh['history']})")
        if rh.get("index") not in (None, "ok"):
            flag("degraded", f"the data repo could not read Blizzard's house list ({rh['index']})")
    out["fetch"] = fetch

    # ── per house and scope: published, fetched, imported, coverage ─────────
    start = now - WINDOW_MS
    houses, missing_houses, missing_scopes = [], [], []
    cov = {"hourly": 0, "gaps": 0, "broken": 0, "none": 0}
    worst_gap = None
    for hid in house_ids:
        mk = _market_of(repo, region, hid)
        # HouseFilter.house: everything while no market of yours is known, or "Import all houses"
        used = True if (all_houses or not known) else bool(mk and not mk["provisional"])
        row: dict = {"house_id": hid, "name": names.get(str(hid)), "market_id": mk["market_id"] if mk else None,
                     "imported_by_this_app": used, "declared": None if declared is None else hid in declared,
                     "scopes": {}}
        any_snap = False
        for scope in SCOPES:
            lst = (snaps.get(str(hid)) or {}).get(scope) or []
            any_snap = any_snap or bool(lst)
            times = [x[0] for x in lst]
            largest, hours = _gaps(times, start, now)
            c = _coverage(largest, len([t for t in times if t >= start]))
            e = by_scope.get((hid, scope))
            fetched = [x[1] for x in lst if isinstance(x[1], int)]
            imported = [x[0] for x in lst if x[2]]
            got = None
            if mk:
                got = repo.one("""SELECT MAX(observed_at) AS observed_at, MAX(ingested_at) AS ingested_at, COUNT(*) AS n
                                  FROM ingest_batch WHERE market_id=? AND source='blizzard_api' AND scope=?
                                    AND observed_at>=?""", (mk["market_id"], scope, start))
            sc: dict = {
                "published": len(lst), "newest_published_at": max(times) if times else None,
                "hours_with_snapshot": hours, "largest_gap_ms": largest, "coverage": c,
                # last successful fetch: the repo's own record when it publishes one; else the newest
                # snapshot's fetch time (a lower bound: later fetches that found nothing new aren't recorded)
                "last_fetch_ok_at": e["last_ok"] if e else (max(fetched) if fetched else None),
                "last_fetch_ok_basis": "data repo health" if e else ("newest snapshot's fetch time" if fetched else None),
                "fetch_status": e["status"] if e else None,
                "consecutive_failures": e["consecutive_failures"] if e else None,
                "last_error": e["last_error"] if e else None, "last_error_at": e["last_error_at"] if e else None,
                "imported": len(imported) if used else None,
                "not_imported": len(lst) - len(imported) if used else None,
                "newest_imported_at": max(imported) if imported else None,
                "batches_24h": got["n"] if got else None,
                "newest_batch_observed_at": got["observed_at"] if got else None,
                "newest_batch_ingested_at": got["ingested_at"] if got else None,
            }
            row["scopes"][scope] = sc
            if not lst:
                missing_scopes.append({"house_id": hid, "scope": scope})
            if not used:
                continue
            cov[c] += 1
            if largest is not None:
                worst_gap = largest if worst_gap is None else max(worst_gap, largest)
            label = f"house {hid} {scope}"
            if c == "none":
                flag("degraded", f"{label}: no snapshot published in the last 24 h")
            elif c == "broken":
                flag("degraded", f"{label}: a {(largest or 0) // H} h gap in the last 24 h (demand can't be measured across more than "
                                 f"{lifecycle.MAX_GAP_MS // H} h)")
            elif c == "gaps":
                flag("degraded", f"{label}: snapshots are not hourly (largest gap {(largest or 0) // H} h in the last 24 h)")
            if e and e["status"] in ("failing", "missing"):
                flag("degraded", f"{label}: the data repo's last {e['consecutive_failures'] or '?'} fetch(es) failed ({e['last_error'] or 'unknown'})")
        if not any_snap:
            missing_houses.append(hid)
        houses.append(row)
    out["houses"] = houses
    out["missing"] = {"houses": missing_houses[:LIST_MAX], "scopes": missing_scopes[:2 * LIST_MAX]}
    n_used = sum(1 for h in houses if h["imported_by_this_app"])
    out["coverage_24h"] = {"houses_imported": n_used, "houses_listed": len(houses), "scopes_hourly": cov["hourly"],
                           "scopes_with_gaps": cov["gaps"], "scopes_broken": cov["broken"], "scopes_without": cov["none"],
                           "largest_gap_ms": worst_gap}
    if not houses:
        flag("failing", "the manifest lists no houses")

    # ── import status ───────────────────────────────────────────────────────
    imp = _import_state(repo)
    out["import"] = imp
    if imp["state"] == "unknown":
        unknown.append("import")
        flag("unknown", "no record of what the last sync imported")
    elif imp["state"] == "failed":
        flag("failing", "nothing could be imported in the last sync: " + "; ".join(f"{f.get('path')} ({f.get('cls')})" for f in imp["failed"][:3]))
    elif imp["state"] == "partial":
        flag("degraded", f"{len(imp['failed'])} file(s) failed in the last sync: "
             + "; ".join(f"{f.get('path')} ({f.get('cls')})" for f in imp["failed"][:3]))
    elif imp["state"] == "behind":
        flag("degraded", "the import is behind: more files are waiting than one sync takes")

    # ── daily history ───────────────────────────────────────────────────────
    out["history"] = _history(st, hist, {h["house_id"]: h["imported_by_this_app"] for h in houses}, now, flag, unknown)

    # ── integrity failures and recovery ─────────────────────────────────────
    integ = _integrity(repo)
    out["integrity"] = integ
    if integ["open"]:
        kinds = sorted({f"{f.get('kind')}: {f.get('cls')}" for f in integ["open"]})
        flag("degraded", f"{len(integ['open'])} file(s) from the data repo can't be imported ({', '.join(kinds[:4])})")
    if integ["expired"]:
        flag("degraded", f"{integ['expired']} file(s) left the data repo without ever importing (recent, see integrity.recent)")
    out["recovery"] = _recovery(integ, sync)

    # ── parity: are both sides computing with the same rules? ───────────────
    par = _parity(st.get("pipeline"))
    out["parity"] = par
    if par["demand_classifier"] == "differs":
        flag("degraded", "the data repo and this app run different versions of the demand classifier: "
                         "its history demand numbers and this app's own are not computed the same way")
    elif par["demand_classifier"] == "unknown":
        unknown.append("parity.demand_classifier")

    # ── item metadata ───────────────────────────────────────────────────────
    it = st.get("items") or {}
    out["items"] = {"count": it.get("count"), "pending": it.get("pending"), "missing": it.get("missing"),
                    "note": "items Blizzard's static data doesn't have stay unknown: no name or vendor price is guessed"}
    if it.get("missing") is None:
        unknown.append("items.missing")

    if unknown and status == "healthy":
        # every check that has an answer passed, but some have none: that is not "healthy"
        status = "unknown"
        reasons.append("not everything could be checked: " + ", ".join(unknown[:8]))
    out["status"] = status
    return out


def _import_state(repo: SQLiteRepository) -> dict:
    s = repo.get_setting("hub.import_state")
    if not isinstance(s, dict):
        return {"state": "unknown", "at": None, "snapshots": None, "history": None, "items": None, "recipes": None, "failed": []}
    sn, hi = s.get("snapshots") or {}, s.get("history") or {}
    failed = [f for f in (s.get("failed") or []) if isinstance(f, dict)][:20]
    new = (sn.get("new") or 0) + (hi.get("new") or 0) + sum(1 for k in ("items", "recipes") if s.get(k) == "imported")
    if failed and not new and (sn.get("imported") or 0) == 0:
        state = "failed"
    elif failed:
        state = "partial"
    elif sn.get("deferred"):
        state = "behind"
    else:
        state = "imported"
    return {"state": state, "at": s.get("at"), "snapshots": sn or None, "history": hi or None,
            "items": s.get("items"), "recipes": s.get("recipes"), "failed": failed,
            "skipped": {"unused_house": (sn.get("skipped_unused_house") or 0) + (hi.get("skipped_unused_house") or 0),
                        "waiting_retry": (sn.get("waiting_retry") or 0) + (hi.get("waiting_retry") or 0),
                        "deferred_to_next_sync": sn.get("deferred") or 0,
                        "reasons": {"unused_house": "a house none of your markets uses (Settings: Import all houses)",
                                    "waiting_retry": "failed an integrity check several times; tried again every 6 h",
                                    "deferred_to_next_sync": "more files than one sync takes"}}}


def _history(st: dict, hist: dict, used: dict, now: int, flag, unknown: list) -> dict:
    days_all = sorted({d[0] for lst in hist.values() for d in lst})
    expected_last = (now - FINALIZE_SLACK_MS) // DAY - 1
    out: dict = {"days_published": len(days_all), "first_day": days_all[0] if days_all else None,
                 "last_day": days_all[-1] if days_all else None, "keeps_days": st.get("history_days"),
                 "expected_last_day": expected_last, "full_day_snapshots": DAY_SNAPSHOTS,
                 "gaps": [], "thin_days": [], "not_imported": [], "partial": st.get("history_partial")}
    if not days_all:
        out["state"] = "none"
        flag("degraded", "the data repo publishes no daily history yet")
        return out
    state = "complete"
    for hid_s, lst in sorted(hist.items(), key=lambda kv: int(kv[0])):
        hid = int(hid_s)
        have = {d[0] for d in lst}
        missing = [d for d in range(min(have), expected_last + 1) if d not in have]
        thin = [[d[0], d[1]] for d in lst if isinstance(d[1], int) and d[1] < DAY_SNAPSHOTS // 2]
        pending = [d[0] for d in lst if not d[2]]
        if missing and len(out["gaps"]) < LIST_MAX:
            out["gaps"].append({"house_id": hid, "days": missing[:LIST_MAX], "count": len(missing)})
        if thin and len(out["thin_days"]) < LIST_MAX:
            out["thin_days"].append({"house_id": hid, "days": thin[:LIST_MAX], "count": len(thin)})
        if not used.get(hid):
            continue
        if pending and len(out["not_imported"]) < LIST_MAX:
            out["not_imported"].append({"house_id": hid, "days": pending[:LIST_MAX], "count": len(pending)})
        if missing:
            state = "gaps"
            flag("degraded", f"house {hid}: {len(missing)} day(s) missing from the published history "
                             f"(first {missing[0]}, last expected {expected_last})")
        if pending:
            state = "gaps" if state == "gaps" else "importing"
            flag("degraded", f"house {hid}: {len(pending)} published history day(s) not imported yet")
    for hid, is_used in used.items():
        if is_used and str(hid) not in hist:
            state = "gaps"
            flag("degraded", f"house {hid}: no daily history published")
    out["state"] = state
    if out["partial"] is None:
        unknown.append("history.partial_day")      # format 1.0 manifests don't list the day in progress
    return out


def _integrity(repo: SQLiteRepository) -> dict:
    raw = repo.get_setting(hub.FAILURES_KEY, []) or []
    items = [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []

    def view(x: dict) -> dict:
        return {k: x.get(k) for k in ("path", "kind", "cls", "reason", "count", "first_at", "last_at", "state", "resolved_at")}
    open_ = [view(x) for x in items if x.get("state") == "open"]
    return {"open": [x for x in open_ if x["cls"] in hub.INTEGRITY][:LIST_MAX],
            "open_transport": [x for x in open_ if x["cls"] not in hub.INTEGRITY][:LIST_MAX],
            "recovered": sum(1 for x in items if x.get("state") == "recovered"),
            "expired": sum(1 for x in items if x.get("state") == "expired"),
            "recent": [view(x) for x in items if x.get("state") != "open"][:LIST_MAX],
            "kept": hub.FAILURES_MAX}


def _recovery(integ: dict, sync: dict) -> dict:
    n_open = len(integ["open"]) + len(integ["open_transport"])
    last_rec = max((x["resolved_at"] or 0 for x in integ["recent"] if x["state"] == "recovered"), default=None)
    if sync["state"] == "error":
        state = "retrying"               # the sync itself is failing; it retries every 15 minutes
    elif n_open:
        state = "recovering"             # files still listed are tried again on later syncs
    elif integ["expired"]:
        state = "unrecovered"            # some files expired before they could be imported
    elif integ["recovered"]:
        state = "recovered"
    else:
        state = "none_needed"
    return {"state": state, "open_failures": n_open, "recovered": integ["recovered"], "lost": integ["expired"],
            "last_recovered_at": last_rec,
            "how": "a failed file is not marked imported: it is downloaded again on later syncs while the data repo "
                   "lists it (snapshots 24 h, history 30 days); after 3 failed integrity checks, once every 6 h"}


def _parity(pipeline: dict | None) -> dict:
    mine = lifecycle_sha256()
    theirs = (pipeline or {}).get("lifecycle_sha256")
    if not theirs or not mine:
        verdict = "unknown"              # format 1.0 manifests don't say which classifier they ran
    else:
        verdict = "match" if theirs == mine else "differs"
    return {"demand_classifier": verdict, "app_sha256": mine, "repo_sha256": theirs,
            "demand_version": {"app": lifecycle.VERSION, "repo": (pipeline or {}).get("demand_version")},
            "fetcher": (pipeline or {}).get("fetcher")}
