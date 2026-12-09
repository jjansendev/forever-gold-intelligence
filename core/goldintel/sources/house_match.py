"""Match Blizzard's numbered auction houses to your markets using your own scans (docs/HOUSE_MAPPING.md).

Blizzard's Forever API lists 15 houses (5 Alliance, 5 Horde, 5 Blackwater) and every ruleset
returns all of them, so the API alone can't say which house is "US PvP Horde". A Blizzard
snapshot of the same house as your in-game scan shares most exact listings
(item, stack size, unit price); a different house shares few.

Three steps, each recorded in house_audit (rule version RULE_VERSION):

  evidence  every complete scan of yours is compared once with every candidate house's snapshot taken
            within WINDOW_MS: the share of listings found in both (multisets), the best and the
            runner-up house, and whether your own auctions' ids are in that snapshot. Candidates are the
            houses of the same region whose NAME gives the same faction type; the name never says the
            ruleset, so it only narrows the candidates.
  rules     a house is promoted automatically only when (A) MIN_PAIRS independent scans on MIN_DAYS
            distinct days each put it first with overlap >= MIN_OVERLAP and MIN_MARGIN times the
            runner-up, or (B) one of your own auctions was found in its snapshot and in no other
            house's, plus one overlap confirmation; and nothing contradicted it in CONTRA_DAYS days.
            One snapshot, a lone candidate or two houses with similar books never promote.
  merge     sources/house_merge.py files the house under your market in one transaction, reversibly.
            A promoted house that DEMOTE_CONTRA later scans in a row contradict is taken out again.

You can confirm or undo a mapping yourself (confirm / undo below; CLI `houses-confirm`, `houses-undo`).
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from typing import Any

from ..db.repository import SQLiteRepository, now_ms
from ..markets import HOUSE_ALIAS_SOURCE, Market, blizzard_house_alias, parse_blizzard_house
from . import house_merge
from .house_merge import MergeRefused

log = logging.getLogger("goldintel.house_match")
RULE_VERSION = 1               # bump when a threshold or a rule below changes (recorded on every audit row)
WINDOW_MS = 2 * 3_600_000      # Blizzard snapshot within 2h of your scan
MIN_OVERLAP = 0.30             # share of the smaller listing set found in the other
MIN_MARGIN = 3.0               # best must beat the runner-up by this factor
MARGIN_FLOOR = 0.01            # a runner-up below this counts as this (the margin stays finite)
MIN_LISTINGS = 200             # need a reasonably complete scan (and snapshot) to judge
CONTRA_OVERLAP = 0.10          # below this a compared snapshot contradicts the mapping
NEAR_BEST = 0.9                # rule B's overlap confirmation: first, or within 10% of the first
MIN_PAIRS = 3                  # rule A: independent supporting scans ...
MIN_DAYS = 2                   # ... on this many distinct UTC days
MIN_GAP_MS = 6 * 3_600_000     # scans closer than this are one observation (most listings are the same ones)
EVIDENCE_DAYS = 30             # evidence older than this no longer supports a promotion
CONTRA_DAYS = 14               # a contradiction blocks promotion for this long
DEMOTE_CONTRA = 2              # this many contradicting scans in a row take an automatic mapping out again
SETTLE_MS = 3_600_000          # a scan is judged once this old: every house's snapshot around it has been published
SCAN_DAYS = 10                 # how far back unjudged scans are looked at (your raw scans are kept about that long)
MAX_SCANS = 12                 # unjudged scans per market and run
MAX_OWN_IDS = 500
DAY_MS = 86_400_000

RULES = {"version": RULE_VERSION, "window_ms": WINDOW_MS, "min_overlap": MIN_OVERLAP, "min_margin": MIN_MARGIN,
         "min_listings": MIN_LISTINGS, "contra_overlap": CONTRA_OVERLAP, "min_pairs": MIN_PAIRS, "min_days": MIN_DAYS,
         "min_gap_ms": MIN_GAP_MS, "evidence_days": EVIDENCE_DAYS, "contra_days": CONTRA_DAYS,
         "demote_contra": DEMOTE_CONTRA, "near_best": NEAR_BEST}


def _listing_counter(repo: SQLiteRepository, batch_ids: list[int]) -> Counter:
    """Multiset of (item, stack size, unit price) over the batches; a pre-aggregated row counts as its listings."""
    out: Counter = Counter()
    if not batch_ids:
        return out
    q = ",".join("?" * len(batch_ids))
    for r in repo.query(f"SELECT item_key, quantity, unit_buyout, SUM(listing_count) AS n FROM auction_observation "
                        f"WHERE batch_id IN ({q}) AND unit_buyout IS NOT NULL GROUP BY item_key, quantity, unit_buyout",
                        batch_ids):
        out[(r["item_key"], r["quantity"], r["unit_buyout"])] = int(r["n"] or 0)
    return out


def _listing_set(repo: SQLiteRepository, batch_ids: list[int]) -> set[tuple]:
    return set(_listing_counter(repo, batch_ids))


def overlap(mine: Counter, theirs: Counter) -> tuple[int, float]:
    """(listings in both, that count / the smaller book). Multisets: three identical stacks match three."""
    a, b = sum(mine.values()), sum(theirs.values())
    if not a or not b:
        return 0, 0.0
    small, big = (mine, theirs) if len(mine) <= len(theirs) else (theirs, mine)
    shared = sum(min(n, big[k]) for k, n in small.items() if k in big)
    return shared, shared / min(a, b)


def _nearest_batches(repo: SQLiteRepository, market_id: str, source: str, at: int) -> tuple[list[int], int | None]:
    """Batch ids of the source's snapshot closest to `at` (items + commodities taken together), and its time."""
    r = repo.one("SELECT observed_at FROM ingest_batch WHERE market_id=? AND source=? AND ABS(observed_at-?)<=? "
                 "ORDER BY ABS(observed_at-?) LIMIT 1", (market_id, source, at, WINDOW_MS, at))
    if not r:
        return [], None
    return [b["batch_id"] for b in repo.query(
        "SELECT batch_id FROM ingest_batch WHERE market_id=? AND source=? AND ABS(observed_at-?)<=600000",
        (market_id, source, r["observed_at"]))], int(r["observed_at"])


def _own_auctions(repo: SQLiteRepository, market_id: str, at: int) -> list[dict]:
    """Your own auctions (with the client's auction id) that can have been listed around `at`."""
    try:
        return repo.query(
            """SELECT auction_id, item_id, quantity, buyout FROM own_auction_track
               WHERE market_id=? AND auction_id IS NOT NULL AND auction_id > 0 AND first_seen <= ?
                 AND COALESCE(gone_at, outcome_at, last_seen + 172800000) >= ? ORDER BY first_seen DESC LIMIT ?""",
            (market_id, at + WINDOW_MS, at - WINDOW_MS, MAX_OWN_IDS))
    except Exception:  # noqa: BLE001 - a database without the table
        return []


def _own_found(repo: SQLiteRepository, batch_ids: list[int], own: list[dict]) -> int:
    """How many of your auctions are in these batches under the same id WITH the same item and unit price.
    The Blizzard API's auction id and the client's auctionID are assumed to be one id space
    (market/calibration.py relies on it; not confirmed in the client: docs/HOUSE_MAPPING.md). Requiring the
    item and the price to agree makes a chance hit between two unrelated id spaces implausible."""
    if not own or not batch_ids:
        return 0
    by = {f"bz:{o['auction_id']}": o for o in own}
    refs = list(by)
    hit: set[str] = set()
    for b in batch_ids:
        for i in range(0, len(refs), 400):
            chunk = refs[i:i + 400]
            for r in repo.query(f"SELECT auction_ref, item_id, unit_buyout FROM auction_observation WHERE batch_id=? "
                                f"AND auction_ref IN ({','.join('?' * len(chunk))})", (b, *chunk)):
                o = by[r["auction_ref"]]
                qty = max(1, int(o["quantity"] or 1))
                if r["item_id"] == o["item_id"] and r["unit_buyout"] is not None \
                        and abs(int(r["unit_buyout"]) * qty - int(o["buyout"] or 0)) <= qty:
                    hit.add(r["auction_ref"])
    return len(hit)


def _targets(repo: SQLiteRepository) -> list[Market]:
    return [m for m in (repo.get_market(r["market_id"]) for r in repo.query(
        "SELECT DISTINCT market_id FROM ingest_batch WHERE source='addon' AND complete=1")) if m and not m.provisional]


def _candidates(repo: SQLiteRepository, t: Market) -> list[tuple[str, str]]:
    """(house alias, market holding its snapshots) for every house that can be `t`: the house already filed
    under it, and the provisional houses of the same region whose name gives the same faction type."""
    out: list[tuple[str, str]] = []
    mapped = house_merge.mapped_house(repo, t.market_id)
    if mapped:
        out.append((mapped, t.market_id))
    for r in repo.query("SELECT market_id FROM market WHERE provisional=1 ORDER BY market_id"):
        h = repo.get_market(r["market_id"])
        try:
            region, hid = parse_blizzard_house(r["market_id"])
        except ValueError:
            continue
        if h and h.region == t.region and h.faction is not None and h.faction == t.faction:
            out.append((blizzard_house_alias(region, hid), h.market_id))
    return out


def _verdict(e: dict) -> str:
    if e["own_found"] == 0 and e["own_elsewhere"] > 0:
        return "contradict"                      # your auction is in another house's snapshot, not in this one
    if e["rank"] == 1 and e["overlap"] >= MIN_OVERLAP:
        if e["runner_up"] is None:
            return "unopposed"                   # nothing to beat: says little about the other houses
        return "support" if e["overlap"] >= MIN_MARGIN * max(e["runner_up_overlap"], MARGIN_FLOOR) else "ambiguous"
    if e["overlap"] < CONTRA_OVERLAP:
        return "contradict"
    if e["rank"] > 1 and e["best_supported"]:
        return "contradict"                      # another house clearly won this scan
    return "weak"


def compare_scan(repo: SQLiteRepository, t: Market, scan_at: int, cands: list[tuple[str, str]]) -> list[dict] | str:
    """One scan against every candidate: evidence rows (not stored), or the reason there are none."""
    mine = _listing_counter(repo, [b["batch_id"] for b in repo.query(
        "SELECT batch_id FROM ingest_batch WHERE market_id=? AND source='addon' AND observed_at=?", (t.market_id, scan_at))])
    n_mine = sum(mine.values())
    if n_mine < MIN_LISTINGS:
        return "scan too small to match"
    rows: list[dict[str, Any]] = []
    for house, holder in cands:
        batches, snap_at = _nearest_batches(repo, holder, "blizzard_api", scan_at)
        if not batches:
            continue
        theirs = _listing_counter(repo, batches)
        n_theirs = sum(theirs.values())
        if n_theirs < MIN_LISTINGS:
            continue
        shared, ov = overlap(mine, theirs)
        own = _own_auctions(repo, t.market_id, snap_at or scan_at)
        rows.append({"house": house, "market_id": t.market_id, "scan_at": scan_at, "snapshot_at": snap_at, "mine": n_mine,
                     "theirs": n_theirs, "shared": shared, "overlap": round(ov, 4), "own_checked": len(own),
                     "own_found": _own_found(repo, batches, own)})
    if not rows:
        return "no Blizzard snapshot within 2h of your scan"
    rows.sort(key=lambda e: (-e["overlap"], e["house"]))
    for i, e in enumerate(rows):
        other = rows[1] if i == 0 and len(rows) > 1 else rows[0] if i > 0 else None
        e.update(rank=i + 1, candidates=len(rows), runner_up=other["house"] if other else None,
                 runner_up_overlap=other["overlap"] if other else None,
                 margin=round(e["overlap"] / max(other["overlap"], MARGIN_FLOOR), 2) if other else None,
                 own_elsewhere=sum(o["own_found"] for o in rows if o is not e))
    rows[0]["best_supported"] = False
    best = _verdict(rows[0])
    for e in rows:
        e["best_supported"] = best == "support"
        e["verdict"] = best if e is rows[0] else _verdict(e)
    return rows


def collect_evidence(repo: SQLiteRepository, now: int | None = None) -> dict:
    """Compare every scan not judged yet with the candidate houses and record the result (house_audit, kind
    'evidence', once per scan and house). Returns {'new': rows, 'notes': {market: reason}}."""
    now = now or now_ms()
    new: list[dict] = []
    notes: dict[str, str] = {}
    for t in _targets(repo):
        cands = _candidates(repo, t)
        done = {r["scan_at"] for r in repo.query(
            "SELECT DISTINCT scan_at FROM house_audit WHERE kind='evidence' AND market_id=?", (t.market_id,))}
        scans = [int(r["observed_at"]) for r in repo.query(
            "SELECT DISTINCT observed_at FROM ingest_batch WHERE market_id=? AND source='addon' AND complete=1 "
            "AND observed_at BETWEEN ? AND ? ORDER BY observed_at DESC LIMIT ?",
            (t.market_id, now - SCAN_DAYS * DAY_MS, now - SETTLE_MS, MAX_SCANS))]
        if not scans:
            if repo.one("SELECT 1 x FROM ingest_batch WHERE market_id=? AND source='addon' AND complete=1 AND observed_at>?",
                        (t.market_id, now - SETTLE_MS)):
                notes[t.market_id] = "your latest scan is compared once the Blizzard snapshots around it are in (about an hour)"
            continue
        for at in sorted(s for s in scans if s not in done):
            res = compare_scan(repo, t, at, cands) if cands else "no Blizzard house of this faction type imported yet"
            if isinstance(res, str):
                notes[t.market_id] = res           # not recorded: judged again when a snapshot arrives
                continue
            notes.pop(t.market_id, None)
            for e in res:
                repo.conn.execute(
                    """INSERT OR IGNORE INTO house_audit (at, kind, actor, rule_version, house, market_id, scan_at,
                         snapshot_at, mine, theirs, shared, overlap, rank, candidates, runner_up, runner_up_overlap, margin,
                         own_checked, own_found, own_elsewhere, verdict)
                       VALUES (?, 'evidence', 'auto', ?, ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (now, RULE_VERSION, e["house"], e["market_id"], e["scan_at"], e["snapshot_at"], e["mine"], e["theirs"],
                     e["shared"], e["overlap"], e["rank"], e["candidates"], e["runner_up"], e["runner_up_overlap"],
                     e["margin"], e["own_checked"], e["own_found"], e["own_elsewhere"], e["verdict"]))
                new.append(e)
            repo.commit()
    return {"new": new, "notes": notes}


def _independent(rows: list[dict]) -> list[dict]:
    """Rows at least MIN_GAP_MS apart (earliest first): two scans an hour apart see mostly the same listings."""
    out: list[dict] = []
    for r in sorted(rows, key=lambda r: r["scan_at"]):
        if not out or r["scan_at"] - out[-1]["scan_at"] >= MIN_GAP_MS:
            out.append(r)
    return out


def _evidence(repo: SQLiteRepository, house: str, market_id: str, since: int) -> list[dict]:
    return repo.query("SELECT * FROM house_audit WHERE kind='evidence' AND house=? AND market_id=? AND scan_at>? "
                      "ORDER BY scan_at", (house, market_id, since))


def pair_state(repo: SQLiteRepository, house: str, market_id: str, now: int) -> dict:
    """Where a (house, market) pair stands against the promotion rules, with the numbers and what is missing.
    Evidence from before the pair's last undo or demotion does not count."""
    reset = repo.one("SELECT MAX(at) AS a FROM house_audit WHERE house=? AND market_id=? AND kind IN ('undo','demote')",
                     (house, market_id))
    rows = _evidence(repo, house, market_id, max(int((reset or {}).get("a") or 0), now - EVIDENCE_DAYS * DAY_MS))
    supports = _independent([r for r in rows if r["verdict"] == "support"])
    days = sorted({r["scan_at"] // DAY_MS for r in supports})
    contra = [r for r in rows if r["verdict"] == "contradict" and r["scan_at"] >= now - CONTRA_DAYS * DAY_MS]
    own = [r for r in rows if (r["own_found"] or 0) > 0 and (r["own_elsewhere"] or 0) == 0]
    confirm = [r for r in rows if r["overlap"] >= MIN_OVERLAP and r["verdict"] != "contradict"
               and (r["rank"] == 1 or r["overlap"] >= NEAR_BEST * (r["runner_up_overlap"] or 0))]
    rule = None
    if not contra:
        if len(supports) >= MIN_PAIRS and len(days) >= MIN_DAYS:
            rule = "A"
        elif own and confirm:
            rule = "B"
    missing: list[str] = []
    if contra:
        last = max(r["scan_at"] for r in contra)
        missing.append(f"{len(contra)} scan(s) in the last {CONTRA_DAYS} days contradict it (overlap under "
                       f"{CONTRA_OVERLAP:.0%}, another house clearly first, or your auction found in another house); "
                       f"blocked until day {(last + CONTRA_DAYS * DAY_MS) // DAY_MS}")
    elif rule is None:
        if len(supports) < MIN_PAIRS:
            missing.append(f"{MIN_PAIRS - len(supports)} more scan(s) at least {MIN_GAP_MS // 3_600_000} h apart where this "
                           f"house is first with {MIN_OVERLAP:.0%}+ shared listings and {MIN_MARGIN:g}x the runner-up "
                           f"(have {len(supports)} of {MIN_PAIRS})")
        if len(days) < MIN_DAYS:
            missing.append(f"supporting scans on {MIN_DAYS} different days (have {len(days)})")
        if not own:
            missing.append("or one of your own auctions found in this house's snapshot and in no other")
        if [r for r in rows if r["verdict"] == "ambiguous"]:
            missing.append("another house's listings are too similar: overlap alone cannot tell them apart")
        if [r for r in rows if r["verdict"] == "unopposed"]:
            missing.append("scans with no other house to compare do not count: the runner-up is unknown")
    best = max(rows, key=lambda r: r["overlap"], default=None)
    return {"house": house, "market": market_id, "rule": rule, "eligible": rule is not None,
            "scans": len(rows), "supports": len(supports), "support_days": len(days), "contradictions": len(contra),
            "own_auction_matches": len(own), "overlap_confirmations": len(confirm),
            "best_overlap": best and best["overlap"], "last_scan_at": rows[-1]["scan_at"] if rows else None,
            "last": rows[-1] if rows else None, "missing": missing}


def _numbers(st: dict) -> dict:
    last = st.get("last") or {}
    return {"rule": st["rule"], "supports": st["supports"], "support_days": st["support_days"],
            "contradictions": st["contradictions"], "own_auction_matches": st["own_auction_matches"],
            "overlap_confirmations": st["overlap_confirmations"], "best_overlap": st["best_overlap"],
            "last_overlap": last.get("overlap"), "last_runner_up": last.get("runner_up"),
            "last_runner_up_overlap": last.get("runner_up_overlap"), "last_margin": last.get("margin"), "rules": RULES}


def houses(repo: SQLiteRepository, now: int | None = None) -> list[dict]:
    """Every Blizzard house Gold Intel knows, with its status, the evidence per candidate market (best and
    runner-up) and what is still missing. Read-only: for the CLI, an API route and the Settings panel."""
    now = now or now_ms()
    out: list[dict] = []
    for al in repo.query("SELECT external_id, market_id, verified FROM market_alias WHERE source=? ORDER BY external_id",
                         (HOUSE_ALIAS_SOURCE,)):
        house = al["external_id"]
        try:
            region, hid = parse_blizzard_house(house)
        except ValueError:
            continue
        hm = f"forever.{region}.house-{hid}"
        dec = house_merge.last_decision(repo, house)
        row: dict = {"house": house, "house_id": hid, "region": region, "house_market": hm, "rule_version": RULE_VERSION}
        if al["verified"]:
            target = al["market_id"]
            t = repo.get_market(target)
            mine = dec if dec and dec["market_id"] == target and dec["kind"] in house_merge.DECISIONS_ON else None
            post = _evidence(repo, house, target, mine["at"] if mine else 0)
            tail = _independent(post)[-DEMOTE_CONTRA:]
            disputed = bool(tail) and tail[-1]["verdict"] == "contradict"
            row.update(status="confirmed" if mine and mine["kind"] == "confirm" else "matched" if mine else "matched_before_audit",
                       market=target, faction=t.faction if t else None, decided_at=mine and mine["at"],
                       decided_by=mine["actor"] if mine else None, disputed=disputed,
                       scans_since=len(post), contradictions_since=sum(1 for r in post if r["verdict"] == "contradict"),
                       last=post[-1] if post else None,
                       text=(f"filed under {target}" + (" (confirmed by you)" if mine and mine["kind"] == "confirm" else
                                                       " (automatic)" if mine else " (matched before the audit trail)")
                             + ("; DISPUTED: your latest scan does not match this house"
                                + (f" (taken out automatically after {DEMOTE_CONTRA} such scans in a row)"
                                   if mine and mine["kind"] == "promote" else " (your confirmation stays until you undo it)")
                                if disputed else "")))
        else:
            m = repo.get_market(al["market_id"])
            pairs = [pair_state(repo, house, r["market_id"], now) for r in repo.query(
                "SELECT DISTINCT market_id FROM house_audit WHERE kind='evidence' AND house=?", (house,))]
            pairs.sort(key=lambda p: (-p["supports"], -(p["best_overlap"] or 0), p["market"]))
            best = pairs[0] if pairs else None
            undone = dec is not None and dec["kind"] == "undo"
            status = ("undone" if undone and best and dec is not None and dec["market_id"] == best["market"] else
                      "eligible" if best and best["eligible"] else
                      "blocked" if best and best["contradictions"] and best["supports"] else
                      "collecting" if best and (best["supports"] or best["own_auction_matches"]) else
                      "provisional")
            row.update(status=status, market=None, faction=m.faction if m else None, name=(m.note if m else None),
                       candidate=best and best["market"], runner_up=(best and best["last"] or {}).get("runner_up"),
                       pairs=pairs,
                       text={"undone": f"you took it out of {dec['market_id'] if dec else ''}: provisional until you confirm it",
                             "eligible": f"evidence complete for {best and best['market']} (rule {best and best['rule']})",
                             "blocked": "blocked: " + "; ".join((best or {}).get("missing") or []),
                             "collecting": "provisional, collecting evidence: " + "; ".join((best or {}).get("missing") or []),
                             "provisional": "provisional: no scan of yours matches it"
                                            + ("" if m is None or m.faction else " (its name gives no faction type)")}[status])
        out.append(row)
    return out


def _report(repo: SQLiteRepository, notes: dict[str, str], now: int) -> list[dict]:
    """Per market of yours: the latest judged scan's candidates and where the mapping stands (Settings -> Blizzard houses)."""
    report = []
    for t in _targets(repo):
        last = repo.one("SELECT MAX(scan_at) AS s FROM house_audit WHERE kind='evidence' AND market_id=?", (t.market_id,))
        rows = repo.query("SELECT house, overlap, verdict, rank FROM house_audit WHERE kind='evidence' AND market_id=? "
                          "AND scan_at=? ORDER BY rank", (t.market_id, last["s"])) if last and last["s"] else []
        entry: dict = {"market": t.market_id}
        if rows:
            entry["candidates"] = [{"house": "forever.{}.house-{}".format(*parse_blizzard_house(r["house"])),
                                    "overlap": round(r["overlap"], 3), "verdict": r["verdict"]} for r in rows]
        mapped = house_merge.mapped_house(repo, t.market_id)
        if mapped:
            hm = "forever.{}.house-{}".format(*parse_blizzard_house(mapped))
            dec = house_merge.last_decision(repo, mapped, t.market_id)
            entry["result"] = f"matched {hm} -> {t.market_id}" + (" (confirmed by you)" if dec and dec["kind"] == "confirm" else "")
            if rows and rows[0]["house"] == mapped and rows[0]["verdict"] == "contradict":
                entry["result"] += "; disputed by your latest scan"
        elif not rows:
            entry["result"] = notes.get(t.market_id) or "no Blizzard snapshot within 2h of your latest scan"
        else:
            st = pair_state(repo, rows[0]["house"], t.market_id, now)
            if st["contradictions"]:
                entry["result"] = "blocked: a scan contradicts the best house"
            elif rows[0]["verdict"] in ("support", "unopposed") or st["supports"]:
                entry["result"] = (f"collecting evidence: {st['supports']} of {MIN_PAIRS} scans on {st['support_days']} of "
                                   f"{MIN_DAYS} days" + ("; no other house to compare" if rows[0]["verdict"] == "unopposed" else ""))
            else:
                entry["result"] = "no clear match yet"
            if notes.get(t.market_id) == "scan too small to match":
                entry["result"] += "; latest scan too small to match"
        report.append(entry)
    return report


def merge_house(repo: SQLiteRepository, house_market: str, target_market: str, *, actor: str = "user",
                now: int | None = None, numbers: dict | None = None) -> int:
    """Re-home a provisional Blizzard house's data into a market (sources/house_merge.apply: one transaction,
    backed up, audited, reversible). Kept for callers of the old name; returns the batches moved."""
    region, hid = parse_blizzard_house(house_market)
    if house_merge.alias_row(repo, blizzard_house_alias(region, hid)) is None and repo.get_market(house_market):
        repo.add_market_alias(HOUSE_ALIAS_SOURCE, blizzard_house_alias(region, hid), house_market, verified=False)
    r = house_merge.apply(repo, blizzard_house_alias(region, hid), target_market, actor=actor, now=now or now_ms(),
                          rule_version=RULE_VERSION, numbers=numbers)
    house_merge.rebuild(repo)
    return int((r.get("moved") or {}).get("ingest_batch") or 0)


def confirm(repo: SQLiteRepository, house: str, market_id: str, *, yes: bool = False, now: int | None = None) -> dict:
    """You say this house is that market. Without yes=True: only what would happen (plan, evidence, warnings).
    With it: the merge, recorded as 'confirm' by 'user'. Refused (ok False, errors) when the region or the
    name's faction type does not fit, or the market already has a house."""
    now = now or now_ms()
    region, hid = parse_blizzard_house(house, _default_region(repo))
    house = blizzard_house_alias(region, hid)
    pl = house_merge.plan(repo, house, market_id, actor="user")
    st = pair_state(repo, house, market_id, now) if pl.get("state") != "invalid" else None
    out: dict[str, Any] = {"ok": pl["ok"], "applied": False, "house": house, "market": market_id, "plan": pl, "evidence": st,
           "errors": pl["errors"], "warnings": list(pl["warnings"])}
    if st and not st["eligible"] and pl["state"] == "provisional":
        out["warnings"].append("the evidence does not meet the automatic rule: " + ("; ".join(st["missing"]) or "no scans compared"))
    if not yes or not pl["ok"] or pl["state"] == "already":
        return out
    try:
        res = house_merge.apply(repo, house, market_id, actor="user", now=now, rule_version=RULE_VERSION,
                                numbers=_numbers(st) if st else None)
    except MergeRefused as e:
        return {**out, "ok": False, "errors": [str(e)]}
    house_merge.rebuild(repo)
    repo.set_setting("rollup_version", now)
    _publish(repo, {}, now)
    return {**out, "applied": res["state"] == "merged", "result": res}


def undo(repo: SQLiteRepository, house: str, *, yes: bool = False, now: int | None = None) -> dict:
    """Take a house out of your market again (yours or an automatic one). Without yes=True: only the plan.
    Recorded as 'undo' by 'user'; the pair is not promoted automatically again until you confirm it."""
    now = now or now_ms()
    region, hid = parse_blizzard_house(house, _default_region(repo))
    house = blizzard_house_alias(region, hid)
    pl = house_merge.undo_plan(repo, house)
    out: dict[str, Any] = {"ok": True, "applied": False, "house": house, "market": pl.get("market"), "plan": pl,
                           "errors": [], "warnings": []}
    if pl["state"] != "applied":
        out["warnings"].append(f"{house} is not filed under any market: nothing to undo")
        return out
    if not yes:
        return out
    res = house_merge.undo(repo, house, actor="user", now=now, rule_version=RULE_VERSION)
    house_merge.rebuild(repo)
    repo.set_setting("rollup_version", now)
    _publish(repo, {}, now)
    return {**out, "applied": res["state"] == "undone", "result": res}


def audit_trail(repo: SQLiteRepository, house: str | None = None, limit: int = 200) -> list[dict]:
    """The newest audit rows (evidence and decisions), optionally of one house; detail parsed."""
    q, args = "SELECT * FROM house_audit", []
    if house:
        region, hid = parse_blizzard_house(house, _default_region(repo))
        q, args = q + " WHERE house=?", [blizzard_house_alias(region, hid)]
    rows = repo.query(q + " ORDER BY audit_id DESC LIMIT ?", (*args, max(1, min(int(limit), 2000))))
    for r in rows:
        r["detail"] = json.loads(r["detail"]) if r["detail"] else None
    return rows


def _default_region(repo: SQLiteRepository) -> str | None:
    r = repo.query("SELECT DISTINCT region FROM market")
    return r[0]["region"] if len(r) == 1 else None


def _publish(repo: SQLiteRepository, notes: dict[str, str], now: int) -> list[dict]:
    report = _report(repo, notes, now)
    repo.set_setting("house_match", {"at": now, "rule_version": RULE_VERSION, "report": report,
                                     "houses": [{k: h.get(k) for k in ("house", "house_market", "status", "market", "candidate",
                                                                       "text", "disputed")} for h in houses(repo, now)]})
    return report


def match_houses(repo: SQLiteRepository, now: int | None = None) -> list[dict]:
    """Record new evidence, then apply the rules: promote a house whose evidence is complete, take an
    automatic mapping out again when later scans contradict it. Everything else stays provisional.
    Returns the per-market report (also stored in the setting 'house_match')."""
    now = now or now_ms()
    ev = collect_evidence(repo, now)
    changed = False
    # 1. later scans against what is already filed: an automatic mapping is taken out, yours is only flagged
    for al in repo.query("SELECT external_id, market_id FROM market_alias WHERE source=? AND verified=1", (HOUSE_ALIAS_SOURCE,)):
        house, target = al["external_id"], al["market_id"]
        dec = house_merge.last_decision(repo, house, target)
        if not dec or dec["kind"] != "promote":
            continue
        post = _independent(_evidence(repo, house, target, dec["at"]))
        tail = post[-DEMOTE_CONTRA:]
        if len(tail) == DEMOTE_CONTRA and all(r["verdict"] == "contradict" for r in tail):
            nums = {"contradicting_scans": [{"scan_at": r["scan_at"], "overlap": r["overlap"]} for r in tail], "rules": RULES}
            house_merge.undo(repo, house, actor="auto", now=now, rule_version=RULE_VERSION, numbers=nums)
            repo.add_quality_issue("house_unmatched", f"{house} taken out of {target}: {DEMOTE_CONTRA} scans in a row "
                                                      f"did not match it", target)
            log.warning("house %s demoted from %s: %s", house, target, nums["contradicting_scans"])
            changed = True
    # 2. supporting evidence voided by a new contradiction: recorded once, with the numbers
    for e in ev["new"]:
        if e["verdict"] != "contradict" or house_merge.mapped_house(repo, e["market_id"]) == e["house"]:
            continue
        st = pair_state(repo, e["house"], e["market_id"], now)
        if st["supports"] or st["own_auction_matches"]:
            repo.conn.execute(
                "INSERT INTO house_audit (at, kind, actor, rule_version, house, market_id, scan_at, overlap, detail) "
                "VALUES (?, 'reject', 'auto', ?, ?,?,?,?,?)",
                (now, RULE_VERSION, e["house"], e["market_id"], e["scan_at"], e["overlap"],
                 json.dumps({"numbers": _numbers(st), "reason": "a scan contradicts earlier supporting evidence"}, sort_keys=True)))
            repo.commit()
    # 3. promotions: only a complete rule, one house per market, one market per house, never against your undo
    pairs = {(e["house"], e["market_id"]) for e in repo.query(
        "SELECT DISTINCT house, market_id FROM house_audit WHERE kind='evidence' AND scan_at>?", (now - EVIDENCE_DAYS * DAY_MS,))}
    states = {p: pair_state(repo, p[0], p[1], now) for p in sorted(pairs)}
    for (house, target), st in states.items():
        if not st["eligible"]:
            continue
        arow = house_merge.alias_row(repo, house)
        if not arow or arow["verified"] or house_merge.mapped_house(repo, target):
            continue
        prior = house_merge.last_decision(repo, house, target)
        if prior and prior["kind"] == "undo":
            continue                                  # you took it out: only you put it back
        rivals = [m for (h, m), s in states.items() if h == house and m != target and (s["supports"] or s["own_auction_matches"])]
        if rivals:
            log.info("house %s fits %s and %s: not promoted", house, target, rivals)
            continue
        try:
            res = house_merge.apply(repo, house, target, actor="auto", now=now, rule_version=RULE_VERSION, numbers=_numbers(st))
        except MergeRefused as e:
            log.info("house %s -> %s not promoted: %s", house, target, e)
            continue
        if res["state"] == "merged":
            changed = True
            repo.add_quality_issue("house_matched", f"{res['house_market']} merged into {target} (rule {st['rule']}, "
                                                    f"{st['supports']} scans on {st['support_days']} days, best overlap "
                                                    f"{st['best_overlap']:.2f})", target)
            log.info("matched %s -> %s (rule %s)", res["house_market"], target, st["rule"])
    if changed:
        house_merge.rebuild(repo)
        repo.commit()
        repo.set_setting("rollup_version", now)
    return _publish(repo, ev["notes"], now)
