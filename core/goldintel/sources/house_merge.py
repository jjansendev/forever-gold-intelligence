"""File a Blizzard house's data under one of your markets, reversibly (docs/HOUSE_MAPPING.md).

Gold Intel has no read-time alias: every reader takes one market id. What exists is the write-time alias
(sources/blizzard.house_market): once market_alias says a house is verified for a market, new snapshots and
repo history are imported under that market. So a promotion has to move the house's existing rows next to
your own, or its history would stop at the switch. This module does that move as ONE transaction, writes
what it replaced to house_merge_backup first (verified by count before anything is removed), and can undo
it:

  raw      ingest_batch + auction_observation: re-keyed (batch ids stay; the demand, supply-flow and
           hour-of-day models pair a snapshot with the previous one of the same market and source, so the
           chain continues unbroken and nothing is counted twice). The one exception: a listing your market
           already holds from the SAME snapshot (same source, time, auction id, item, size and price) is not
           stored twice; your market's identical row is the copy. A listing that differs under the same id
           refuses the merge.
  daily    price_daily: a day both have is reconciled by the importer's rule (sources/hub.import_history):
           your own row wins; between two Blizzard-only rows the one built from more snapshots. Both rows of
           such a day are backed up. `sources` is never rewritten: a repo row stays 'repo:blizzard_api'.
  demand   demand2_daily / supply_flow_daily / price_hourly are built from Blizzard snapshots only, so your
           market normally has none before the merge; a row both have keeps yours (both backed up). Demand
           readers take the best source per day (market/demand._best_per_day), never a sum.
  yours    watchlist, alerts, positions, third-party history and data-quality rows on the provisional house
           follow it (each moved or left-out row is in the backup).

undo() puts back exactly what apply() found: Blizzard batches and Blizzard-only daily rows go back to the
provisional house (including what was imported since: it is that house's data), the backed-up rows of both
sides are restored, aliases return to unverified. Idempotent: applying an applied mapping, or undoing one
that is not applied, changes nothing and records nothing.
"""
from __future__ import annotations

import json
import logging

from ..db.repository import SQLiteRepository
from ..markets import HOUSE_ALIAS_SOURCE, Market, house_faction_consistent, parse_blizzard_house, provisional_blizzard_house

log = logging.getLogger("goldintel.house_merge")

BLIZZARD_SOURCES = ("blizzard_api", "repo:blizzard_api")     # price_daily.sources of a Blizzard-only row
# derived tables: key columns besides market_id
DERIVED = {"price_daily": ("item_key", "day"), "demand2_daily": ("item_key", "day", "source"),
           "price_hourly": ("day", "item_key"), "supply_flow_daily": ("item_key", "day")}
USER_KEYED = {"external_daily": ("source", "item_key", "day"), "external_fetch": ("source", "item_key"),
              "watchlist": ("item_key",)}
USER_ID = {"price_alert": "alert_id", "portfolio_position": "position_id", "data_quality_issue": "issue_id"}
DECISIONS_ON = ("promote", "confirm")
DECISIONS_OFF = ("undo", "demote")


class MergeRefused(ValueError):
    """The mapping cannot be applied or undone as asked; the message says why. Nothing was changed."""


def _enc(row) -> str:
    return json.dumps({k: ({"__b": v.hex()} if isinstance(v, (bytes, memoryview)) else v) for k, v in dict(row).items()},
                      sort_keys=True)


def _dec(text: str) -> dict:
    return {k: (bytes.fromhex(v["__b"]) if isinstance(v, dict) and "__b" in v else v) for k, v in json.loads(text).items()}


def _has(c, table: str) -> bool:
    return c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def _insert(c, table: str, row: dict, how: str = "INSERT OR REPLACE") -> None:
    cols = list(row)
    c.execute(f"{how} INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", [row[k] for k in cols])


def alias_row(repo: SQLiteRepository, house: str) -> dict | None:
    return repo.one("SELECT market_id, verified FROM market_alias WHERE source=? AND external_id=?",
                    (HOUSE_ALIAS_SOURCE, house))


def mapped_house(repo: SQLiteRepository, market_id: str) -> str | None:
    """The Blizzard house (alias) verified for this market, if any."""
    r = repo.one("SELECT external_id FROM market_alias WHERE source=? AND market_id=? AND verified=1 ORDER BY external_id",
                 (HOUSE_ALIAS_SOURCE, market_id))
    return r["external_id"] if r else None


def last_decision(repo: SQLiteRepository, house: str, market_id: str | None = None) -> dict | None:
    """The latest decision row of a house (optionally for one market), or None (also on a database without
    the audit table)."""
    try:
        q = "SELECT * FROM house_audit WHERE house=? AND kind<>'evidence' AND kind<>'reject'"
        args: list = [house]
        if market_id:
            q += " AND market_id=?"
            args.append(market_id)
        return repo.one(q + " ORDER BY audit_id DESC LIMIT 1", args)
    except Exception:  # noqa: BLE001 - no table
        return None


def _house_market(repo: SQLiteRepository, house: str, name_hint: str | None = None) -> Market:
    region, hid = parse_blizzard_house(house)
    m = repo.get_market(f"forever.{region}.house-{hid}")
    return m or provisional_blizzard_house(region, hid, name_hint)


def _conflicts(c, table: str, keys: tuple, house_market: str, target: str) -> list[tuple[dict, dict]]:
    on = " AND ".join(f"t.{k}=h.{k}" for k in keys)
    order = ", ".join(f"h.{k}" for k in keys)
    hs = c.execute(f"SELECT h.* FROM {table} h JOIN {table} t ON t.market_id=? AND {on} WHERE h.market_id=? ORDER BY {order}",
                   (target, house_market)).fetchall()
    ts = c.execute(f"SELECT t.* FROM {table} h JOIN {table} t ON t.market_id=? AND {on} WHERE h.market_id=? ORDER BY {order}",
                   (target, house_market)).fetchall()
    return [(dict(a), dict(b)) for a, b in zip(hs, ts)]


def house_row_wins(house_row: dict, target_row: dict) -> bool:
    """price_daily, a day both have: the importer's rule (sources/hub.import_history). Your own row (any
    source other than Blizzard's) always stays; between two Blizzard-only rows the house's replaces yours
    only when it was built from more snapshots."""
    if target_row["sources"] not in BLIZZARD_SOURCES:
        return False
    return (house_row["snapshots"] or 0) > (target_row["snapshots"] or 0)


def check(repo: SQLiteRepository, house: str, target: str, *, actor: str = "user") -> dict:
    """Can this house be filed under this market? {'ok', 'errors', 'warnings', 'state', 'house_market'}.
    Errors refuse it for everyone; the unknown-faction case is a warning for you and an error for the
    automatic path (the name is the only constraint the API gives)."""
    errors: list[str] = []
    warnings: list[str] = []
    try:
        region, hid = parse_blizzard_house(house)
    except ValueError as e:
        return {"ok": False, "errors": [str(e)], "warnings": [], "state": "invalid", "house_market": None}
    al = alias_row(repo, house)
    hm = f"forever.{region}.house-{hid}"
    t = repo.get_market(target)
    if al and al["verified"] and al["market_id"] == target:
        return {"ok": True, "errors": [], "warnings": [], "state": "already", "house_market": hm}
    if t is None:
        errors.append(f"unknown market {target}")
    elif t.provisional:
        errors.append(f"{target} is itself a provisional Blizzard house; choose one of your markets")
    if al is None:
        errors.append(f"house {house} has not been imported (no Blizzard alias)")
    elif al["verified"]:
        errors.append(f"house {house} is already filed under {al['market_id']}; undo that first")
    other = mapped_house(repo, target) if t else None
    if other and other != house:
        errors.append(f"{target} already has house {other}; undo that first (one house per market)")
    h = repo.get_market(hm)
    if h is None and al is not None and not al["verified"]:
        errors.append(f"provisional market {hm} is missing")
    if h is not None and t is not None:
        if h.region != t.region:
            errors.append(f"region differs: house {h.region}, market {t.region}")
        fit = house_faction_consistent(h, t)
        if fit is False:
            errors.append(f"faction type differs: the house is named {h.faction}, the market is {t.faction}")
        elif fit is None:
            msg = "the house's name gives no faction type, so the faction constraint cannot be checked"
            (warnings if actor == "user" else errors).append(msg)
    return {"ok": not errors, "errors": errors, "warnings": warnings, "state": "provisional", "house_market": hm}


def plan(repo: SQLiteRepository, house: str, target: str, *, actor: str = "user") -> dict:
    """What apply() would do, without doing it: row counts per table, days both have, and the checks."""
    out = check(repo, house, target, actor=actor)
    hm = out["house_market"]
    if not hm or out["state"] != "provisional":
        return out
    c = repo.conn
    n = lambda q, *a: int(c.execute(q, a).fetchone()[0])  # noqa: E731
    out["move"] = {"ingest_batch": n("SELECT COUNT(*) FROM ingest_batch WHERE market_id=?", hm),
                   "auction_observation": n("SELECT COALESCE(SUM(rows_accepted),0) FROM ingest_batch WHERE market_id=?", hm)}
    out["both_have"] = {}
    for tbl, keys in {**DERIVED, **USER_KEYED}.items():
        if not _has(c, tbl):
            continue
        on = " AND ".join(f"t.{k}=h.{k}" for k in keys)
        out["move"][tbl] = n(f"SELECT COUNT(*) FROM {tbl} WHERE market_id=?", hm)
        out["both_have"][tbl] = n(f"SELECT COUNT(*) FROM {tbl} h JOIN {tbl} t ON t.market_id=? AND {on} WHERE h.market_id=?",
                                  target, hm)
    for tbl in USER_ID:
        if _has(c, tbl):
            out["move"][tbl] = n(f"SELECT COUNT(*) FROM {tbl} WHERE market_id=?", hm)
    d = c.execute("SELECT MIN(day), MAX(day) FROM price_daily WHERE market_id=?", (hm,)).fetchone()
    out["house_days"] = [d[0], d[1]] if d and d[0] is not None else None
    out["text"] = (f"{house} ({hm}) -> {target}: {out['move']['ingest_batch']} snapshot batch(es) with about "
                   f"{out['move']['auction_observation']} listings and {out['move'].get('price_daily', 0)} daily price rows are "
                   f"filed under {target}; {out['both_have'].get('price_daily', 0)} day/item rows exist in both (yours win; both "
                   f"copies are backed up); new Blizzard snapshots of this house then go to {target}. Nothing is deleted "
                   f"without a backup row; `houses-undo {house}` puts everything back.")
    return out


def apply(repo: SQLiteRepository, house: str, target: str, *, actor: str, now: int, rule_version: int,
          numbers: dict | None = None) -> dict:
    """File the house under `target` (one transaction). actor 'auto' records a 'promote' decision, 'user' a
    'confirm'. Returns {'state': 'merged' | 'already', 'audit_id', counts...}; raises MergeRefused with the
    reasons when the mapping is not allowed (nothing changed)."""
    if actor not in ("auto", "user"):
        raise ValueError("actor must be 'auto' or 'user'")
    chk = check(repo, house, target, actor=actor)
    if chk["state"] == "already":
        return {"state": "already", "house": house, "market": target}
    if not chk["ok"]:
        raise MergeRefused("; ".join(chk["errors"]))
    hm = chk["house_market"]
    c = repo.conn
    repo.commit()
    c.execute("BEGIN IMMEDIATE")
    try:
        mrow = dict(c.execute("SELECT * FROM market WHERE market_id=?", (hm,)).fetchone())
        detail: dict = {"house_market": mrow, "numbers": numbers or {}, "warnings": chk["warnings"]}
        aid = c.execute("INSERT INTO house_audit (at, kind, actor, rule_version, house, market_id) VALUES (?,?,?,?,?,?)",
                        (now, "promote" if actor == "auto" else "confirm", actor, rule_version, house, target)).lastrowid
        backups: list[tuple] = []
        counts: dict = {"moved": {}, "both_had": {}}

        # raw: re-key, nothing removed. A clash with a listing your market already holds (old wide unique
        # index, same source, time and auction) raises and rolls the whole merge back: never a silent delete.
        detail["batches"] = [r[0] for r in c.execute("SELECT batch_id FROM ingest_batch WHERE market_id=? ORDER BY batch_id", (hm,))]
        days_house = {r[0] for r in c.execute("SELECT DISTINCT observed_at / 86400000 FROM ingest_batch WHERE market_id=?", (hm,))}
        days_own = {r[0] for r in c.execute("SELECT DISTINCT observed_at / 86400000 FROM ingest_batch WHERE market_id=? "
                                            "AND source NOT IN ('blizzard_api')", (target,))}
        # the same snapshot already imported under your market (same source, time and auction id): the house's
        # copy is dropped only when your market's row is identical (that row is the verified copy); a listing
        # that differs under the same id refuses the merge
        clash = """FROM ingest_batch hb JOIN ingest_batch tb ON tb.market_id=? AND tb.source=hb.source
                     AND tb.observed_at=hb.observed_at
                   JOIN auction_observation o ON o.batch_id=hb.batch_id
                   JOIN auction_observation t ON t.batch_id=tb.batch_id AND t.auction_ref=o.auction_ref
                   WHERE hb.market_id=?"""
        differ = c.execute(f"SELECT COUNT(*) {clash} AND NOT (t.item_key=o.item_key AND t.quantity=o.quantity "
                           f"AND t.unit_buyout IS o.unit_buyout)", (target, hm)).fetchone()[0]
        if differ:
            raise MergeRefused(f"{differ} listing(s) of the same snapshot and auction id differ between {hm} and {target}")
        counts["duplicates_dropped"] = c.execute(f"DELETE FROM auction_observation WHERE obs_id IN (SELECT o.obs_id {clash})",
                                                 (target, hm)).rowcount
        counts["moved"]["auction_observation"] = c.execute(
            "UPDATE auction_observation SET market_id=? WHERE market_id=?", (target, hm)).rowcount
        counts["moved"]["ingest_batch"] = c.execute("UPDATE ingest_batch SET market_id=? WHERE market_id=?", (target, hm)).rowcount

        # derived: a row both have is backed up on both sides, then reconciled
        reroll: list[tuple] = []
        for tbl, keys in DERIVED.items():
            if not _has(c, tbl):
                continue
            where = " AND ".join(f"{k}=?" for k in keys)
            both = _conflicts(c, tbl, keys, hm, target)
            for hrow, trow in both:
                wins = tbl == "price_daily" and house_row_wins(hrow, trow)
                backups.append((aid, tbl, "house", "moved" if wins else "dropped", _enc(hrow)))
                backups.append((aid, tbl, "target", "replaced" if wins else "kept", _enc(trow)))
                key = [hrow[k] for k in keys]
                c.execute(f"DELETE FROM {tbl} WHERE market_id=? AND {where}", [target if wins else hm, *key])
                if tbl == "price_daily" and not wins and int(hrow["day"]) in days_house and int(hrow["day"]) in days_own:
                    reroll.append((target, hrow["item_key"], int(hrow["day"])))
            counts["both_had"][tbl] = len(both)
            counts["moved"][tbl] = c.execute(f"UPDATE {tbl} SET market_id=? WHERE market_id=?", (target, hm)).rowcount

        # your rows on the provisional house (watchlist, alerts, positions, third-party history)
        for tbl, keys in USER_KEYED.items():
            if not _has(c, tbl):
                continue
            where = " AND ".join(f"{k}=?" for k in keys)
            both = _conflicts(c, tbl, keys, hm, target)
            for hrow, _trow in both:
                backups.append((aid, tbl, "house", "dropped", _enc(hrow)))
                c.execute(f"DELETE FROM {tbl} WHERE market_id=? AND {where}", [hm, *[hrow[k] for k in keys]])
            for r in c.execute(f"SELECT * FROM {tbl} WHERE market_id=?", (hm,)).fetchall():
                backups.append((aid, tbl, "house", "moved", _enc(r)))
            counts["both_had"][tbl] = len(both)
            counts["moved"][tbl] = c.execute(f"UPDATE {tbl} SET market_id=? WHERE market_id=?", (target, hm)).rowcount
        for tbl in USER_ID:
            if not _has(c, tbl):
                continue
            for r in c.execute(f"SELECT * FROM {tbl} WHERE market_id=?", (hm,)).fetchall():
                backups.append((aid, tbl, "house", "moved", _enc(r)))
            counts["moved"][tbl] = c.execute(f"UPDATE {tbl} SET market_id=? WHERE market_id=?", (target, hm)).rowcount

        c.executemany("INSERT INTO house_merge_backup (audit_id, tbl, side, op, row_json) VALUES (?,?,?,?,?)", backups)
        saved = c.execute("SELECT COUNT(*) FROM house_merge_backup WHERE audit_id=?", (aid,)).fetchone()[0]
        if saved != len(backups):
            raise RuntimeError(f"backup incomplete ({saved} of {len(backups)} rows); merge not applied")
        counts["backed_up"] = saved

        detail["aliases"] = [[r[0], r[1], r[2]] for r in c.execute(
            "SELECT source, external_id, verified FROM market_alias WHERE market_id=? ORDER BY source, external_id", (hm,))]
        c.execute("UPDATE market_alias SET market_id=?, verified=1 WHERE market_id=?", (target, hm))
        detail["characters"] = [r[0] for r in c.execute("SELECT character_id FROM character WHERE home_market_id=?", (hm,))]
        c.execute("UPDATE character SET home_market_id=? WHERE home_market_id=?", (target, hm))
        left = {t: c.execute(f"SELECT COUNT(*) FROM {t} WHERE market_id=?", (hm,)).fetchone()[0]
                for t in ("ingest_batch", "auction_observation", *DERIVED, *USER_KEYED, *USER_ID) if _has(c, t)}
        if any(left.values()):
            raise RuntimeError(f"rows left under {hm} after the move: { {t: v for t, v in left.items() if v} }")
        c.execute("DELETE FROM market WHERE market_id=?", (hm,))
        if reroll and _has(c, "rekey_pending"):
            # days your scans and the house's snapshots both cover: rebuilt from both afterwards
            # (rebuild(); the cells wait in rekey_pending, so an interrupted rebuild resumes)
            c.executemany("INSERT OR IGNORE INTO rekey_pending (market_id, item_key, day) VALUES (?,?,?)", reroll)
        counts["reroll"] = len(reroll)
        detail["counts"] = counts
        c.execute("UPDATE house_audit SET detail=? WHERE audit_id=?", (json.dumps(detail, sort_keys=True), aid))
        c.commit()
    except BaseException:
        c.rollback()
        raise
    log.info("house %s filed under %s (%s, audit %s): %s", house, target, actor, aid, counts["moved"])
    return {"state": "merged", "house": house, "market": target, "house_market": hm, "audit_id": aid, **counts}


def undo_plan(repo: SQLiteRepository, house: str) -> dict:
    """What undo() would do: the market the house is filed under and the rows that go back."""
    al = alias_row(repo, house)
    if not al or not al["verified"]:
        return {"ok": True, "state": "not_applied", "house": house, "errors": []}
    target = al["market_id"]
    region, hid = parse_blizzard_house(house)
    hm = f"forever.{region}.house-{hid}"
    c = repo.conn
    n = lambda q, *a: int(c.execute(q, a).fetchone()[0])  # noqa: E731
    dec = last_decision(repo, house, target)
    back = {"ingest_batch": n("SELECT COUNT(*) FROM ingest_batch WHERE market_id=? AND source='blizzard_api'", target),
            "price_daily": n(f"SELECT COUNT(*) FROM price_daily WHERE market_id=? AND sources IN ({','.join('?' * len(BLIZZARD_SOURCES))})",
                             target, *BLIZZARD_SOURCES)}
    restored = n("SELECT COUNT(*) FROM house_merge_backup WHERE audit_id=?", dec["audit_id"]) \
        if dec and dec["kind"] in DECISIONS_ON and _has(c, "house_merge_backup") else 0
    return {"ok": True, "state": "applied", "house": house, "market": target, "house_market": hm, "errors": [],
            "decision": dec and {"kind": dec["kind"], "actor": dec["actor"], "at": dec["at"], "audit_id": dec["audit_id"]},
            "back": back, "restore": restored,
            "text": (f"{house}: {back['ingest_batch']} Blizzard snapshot batch(es) and {back['price_daily']} Blizzard-only daily "
                     f"price rows go back from {target} to the provisional market {hm}; {restored} backed-up row(s) are "
                     f"restored; your own scans and rows stay in {target}; new snapshots of this house are provisional again."
                     + ("" if restored or (dec and dec["kind"] in DECISIONS_ON) else
                        " This mapping was made before the audit trail existed: there is no backup of days both had."))}


def undo(repo: SQLiteRepository, house: str, *, actor: str, now: int, rule_version: int, numbers: dict | None = None) -> dict:
    """Take the house out of your market again (one transaction). actor 'user' records 'undo' (and blocks
    automatic promotion of this pair until you confirm it), 'auto' records 'demote'."""
    if actor not in ("auto", "user"):
        raise ValueError("actor must be 'auto' or 'user'")
    pl = undo_plan(repo, house)
    if pl["state"] != "applied":
        return {"state": "not_applied", "house": house}
    target, hm = pl["market"], pl["house_market"]
    t = repo.get_market(target)
    dec = last_decision(repo, house, target)
    det = json.loads(dec["detail"] or "{}") if dec and dec["kind"] in DECISIONS_ON else {}
    c = repo.conn
    repo.commit()
    c.execute("BEGIN IMMEDIATE")
    try:
        mrow = det.get("house_market")
        if not mrow:           # merged before the audit trail: the faction type is the target's, the ruleset unknown
            name = {"alliance": "Alliance Auction House", "horde": "Horde Auction House",
                    "neutral": "Blackwater Auction House"}.get((t.faction if t else None) or "", "")
            m = provisional_blizzard_house(*parse_blizzard_house(house), name)
            mrow = {"market_id": m.market_id, "region": m.region, "ruleset": None, "faction": m.faction,
                    "house_type": m.house_type, "provisional": 1, "note": m.note, "realm": None}
        _insert(c, "market", mrow, "INSERT OR IGNORE")
        back: dict = {}
        back["ingest_batch"] = c.execute("UPDATE ingest_batch SET market_id=? WHERE market_id=? AND source='blizzard_api'",
                                         (hm, target)).rowcount
        back["auction_observation"] = c.execute(
            "UPDATE auction_observation SET market_id=? WHERE market_id=? AND source='blizzard_api'", (hm, target)).rowcount
        q = ",".join("?" * len(BLIZZARD_SOURCES))
        back["price_daily"] = c.execute(f"UPDATE OR IGNORE price_daily SET market_id=? WHERE market_id=? AND sources IN ({q})",
                                        (hm, target, *BLIZZARD_SOURCES)).rowcount
        for tbl in ("demand2_daily", "price_hourly", "supply_flow_daily"):       # Blizzard snapshots only
            if _has(c, tbl):
                back[tbl] = c.execute(f"UPDATE OR IGNORE {tbl} SET market_id=? WHERE market_id=?", (hm, target)).rowcount
        restored = 0
        if dec and dec["kind"] in DECISIONS_ON and _has(c, "house_merge_backup"):
            rows = c.execute("SELECT backup_id, tbl, side, op, row_json FROM house_merge_backup WHERE audit_id=? ORDER BY backup_id",
                             (dec["audit_id"],)).fetchall()
            for _bid, tbl, side, op, text in rows:
                row = _dec(text)
                if tbl in DERIVED:
                    # both sides as they were (the row carries its market). A house row that had moved is
                    # already back, possibly with newer snapshots folded in: that one is kept.
                    _insert(c, tbl, row, "INSERT OR IGNORE" if (side, op) == ("house", "moved") else "INSERT OR REPLACE")
                elif tbl in USER_KEYED:
                    if op == "moved":
                        keys = USER_KEYED[tbl]
                        c.execute(f"UPDATE OR IGNORE {tbl} SET market_id=? WHERE market_id=? AND "
                                  + " AND ".join(f"{k}=?" for k in keys), [hm, target, *[row[k] for k in keys]])
                    else:
                        _insert(c, tbl, row, "INSERT OR IGNORE")
                elif tbl in USER_ID:
                    c.execute(f"UPDATE {tbl} SET market_id=? WHERE {USER_ID[tbl]}=? AND market_id=?",
                              (hm, row[USER_ID[tbl]], target))
                restored += 1
            c.execute("DELETE FROM house_merge_backup WHERE audit_id=?", (dec["audit_id"],))
        # daily prices built from both (days since the merge): rebuilt from each side's own raw rows afterwards
        reroll = []
        if _has(c, "rekey_pending"):
            for r in c.execute("SELECT item_key, day FROM price_daily WHERE market_id=? AND sources LIKE '%blizzard_api%' "
                               "AND sources NOT IN (?,?)", (target, *BLIZZARD_SOURCES)).fetchall():
                reroll += [(target, r[0], r[1]), (hm, r[0], r[1])]
        aliases = det.get("aliases") or [[HOUSE_ALIAS_SOURCE, house, 0]]
        for src, ext, verified in aliases:
            c.execute("UPDATE market_alias SET market_id=?, verified=? WHERE source=? AND external_id=? AND market_id=?",
                      (hm, int(verified), src, ext, target))
        for cid in det.get("characters") or []:
            c.execute("UPDATE character SET home_market_id=? WHERE character_id=? AND home_market_id=?", (hm, cid, target))
        if reroll:
            c.executemany("INSERT OR IGNORE INTO rekey_pending (market_id, item_key, day) VALUES (?,?,?)", reroll)
        aid = None
        if _has(c, "house_audit"):
            aid = c.execute(
                "INSERT INTO house_audit (at, kind, actor, rule_version, house, market_id, detail) VALUES (?,?,?,?,?,?,?)",
                (now, "undo" if actor == "user" else "demote", actor, rule_version, house, target,
                 json.dumps({"back": back, "restored": restored, "reverses": dec["audit_id"] if dec else None,
                             "numbers": numbers or {}, "blocks_automatic": actor == "user"}, sort_keys=True))).lastrowid
        c.commit()
    except BaseException:
        c.rollback()
        raise
    log.info("house %s taken out of %s (%s): %s, %d backed-up row(s) restored", house, target, actor, back, restored)
    return {"state": "undone", "house": house, "market": target, "house_market": hm, "audit_id": aid,
            "back": back, "restored": restored, "reroll": len(reroll)}


def rebuild(repo: SQLiteRepository) -> int:
    """Rebuild the daily prices a merge or an undo queued (days covered by your scans and the house's
    snapshots). Derived data only: safe to repeat, resumes after an interruption."""
    from ..ingest.variants import rebuild_pending
    try:
        return rebuild_pending(repo)
    except Exception as e:  # noqa: BLE001 - the cells stay queued
        log.warning("daily prices after a house merge: %s", e)
        return 0
