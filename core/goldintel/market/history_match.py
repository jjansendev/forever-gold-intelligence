"""Calibration samples from past play: your sale / expiry / cancellation mail from before your
auctions carried ids (addon < 0.10.7, or auctions the addon never listed), matched to the Blizzard
snapshot listing it most likely was.

The mail gives the character, house, item, stack size, when the auction ended and, for a sale, the
price. Blizzard snapshots of that house (ingest source blizzard_api, kept raw ~4 days) list every
auction with its id, size, price and time-left bucket. A mail is matched to a listing only when
exactly one listing fits; everything else is left out (and counted):

  event time   sale: the mail time minus SALE_MAIL_DELAY_MS (sale money arrives ~1 h later), +-SLACK_MS;
               expiry / cancellation: the mail time +-SLACK_MS
  snapshots    the last complete snapshot of a scope at or before the window's start ("before") and
               the first at or after its end ("after"), at most lifecycle.MAX_GAP_MS apart
  candidates   listings in "before" of the same item and stack size, missing from "after", whose id
               isn't already one of your tracked auctions or another match; and
               sale       its buyout equals the mail's sale price (within one copper a unit)
               expiry     its time-left bucket says it could have expired by the mail time
               cancel     it is the only listing of that item and size in "before" (sold or not): a
                          cancel has no price, so a vanished look-alike can't be told apart
  matched      exactly one candidate (confidence high for a sale: price matched; medium otherwise)
  ambiguous    two or more candidates: not used
  no_match     snapshots on both sides but no listing fits (e.g. posted and gone between two
               snapshots, bought at a bid, or a commodity bought out of a bigger stack): not used
  no_evidence  no snapshot pair around it (raw Blizzard data already pruned, or none imported)
  pending      no snapshot after it yet and it's recent: the "after" snapshot may still arrive; retried

A matched listing then gets the same evidence and classifier verdict as an exact id match
(calibration.classify_own). Those samples are stored in own_auction_hist_match, apart from the exact
id matches in own_auction_track, and every count shown keeps the two apart.
"""
from __future__ import annotations

from ..db.repository import SQLiteRepository
from .calibration import SALE_MAIL_DELAY_MS, SLACK_MS, classify_own
from .lifecycle import BUCKET_H, MAX_GAP_MS

LOOKBACK_DAYS = 30               # mail this old or newer is considered (raw snapshots decide what matches)
PENDING_MS = MAX_GAP_MS + 6 * 3_600_000   # wait this long after the event for the "after" snapshot
FINAL = ("matched", "ambiguous", "no_match", "no_evidence")


def _window(kind: str, at: int) -> tuple[int, int]:
    if kind == "sale":
        return at - SALE_MAIL_DELAY_MS - SLACK_MS, at - SALE_MAIL_DELAY_MS + SLACK_MS
    return at - SLACK_MS, at + SLACK_MS


def _batches(repo: SQLiteRepository, market_id: str, lo: int, hi: int) -> list[tuple[dict, dict]]:
    """(before, after) complete Blizzard snapshot pairs per scope around [lo, hi]."""
    out = []
    for sc in repo.query("SELECT DISTINCT scope FROM ingest_batch WHERE market_id=? AND source='blizzard_api'",
                         (market_id,)):
        q = ("SELECT batch_id, scope, observed_at FROM ingest_batch WHERE market_id=? AND source='blizzard_api' "
             "AND scope=? AND complete=1 AND status='ok' AND observed_at {op} ? ORDER BY observed_at {o} LIMIT 1")
        b = repo.one(q.format(op="<=", o="DESC"), (market_id, sc["scope"], lo))
        a = repo.one(q.format(op=">=", o="ASC"), (market_id, sc["scope"], hi))
        if b and a:
            out.append((dict(b), dict(a)))
    return out


def _evidence(repo: SQLiteRepository, market_id: str, ref: str, scope: str, item_key: str) -> dict:
    """What the snapshots saw of one listing (as calibration.gather_evidence does for tracked ones)."""
    seen = repo.query(
        """SELECT o.batch_id, o.unit_buyout, o.time_left, o.observed_at, o.item_key FROM auction_observation o
           JOIN ingest_batch b ON b.batch_id=o.batch_id
           WHERE o.market_id=? AND o.item_key=? AND o.source='blizzard_api' AND o.auction_ref=? AND b.scope=?
           ORDER BY o.observed_at""", (market_id, item_key, ref, scope))
    last = seen[-1]
    nxt = repo.one("""SELECT batch_id, observed_at FROM ingest_batch WHERE market_id=? AND source='blizzard_api' AND scope=?
                      AND complete=1 AND status='ok' AND observed_at>? ORDER BY observed_at LIMIT 1""",
                   (market_id, scope, last["observed_at"]))
    floor = repo.one("SELECT MIN(unit_buyout) m FROM auction_observation WHERE market_id=? AND item_key=? "
                     "AND observed_at=? AND +batch_id=?",
                     (market_id, last["item_key"], last["observed_at"], last["batch_id"]))["m"]
    cls = gone = None
    if nxt is not None:
        gone = nxt["observed_at"]
        surv = None
        if scope == "commodities":
            surv = repo.one(
                """SELECT MIN(a.unit_buyout) m FROM auction_observation a WHERE a.market_id=? AND a.item_key=?
                   AND a.observed_at=? AND +a.batch_id=? AND EXISTS (SELECT 1 FROM auction_observation b WHERE b.source='blizzard_api' AND b.market_id=?
                     AND b.auction_ref=a.auction_ref AND b.observed_at=? AND b.batch_id=?)""",
                (market_id, last["item_key"], last["observed_at"], last["batch_id"], market_id, gone,
                 nxt["batch_id"]))["m"]
        cls = classify_own(last["time_left"], gone - last["observed_at"], last["unit_buyout"], floor, surv,
                           scope == "commodities")
    return {"snap_scope": scope, "snap_seen": len(seen), "snap_first_at": seen[0]["observed_at"],
            "snap_last_at": last["observed_at"], "snap_time_left": last["time_left"], "snap_unit": last["unit_buyout"],
            "snap_floor": floor, "snap_gone_at": gone, "snap_class": cls}


def _could_expire(tl: str | None, hours: float) -> bool:
    lo = BUCKET_H.get(tl or "", (None,))[0]
    return lo is not None and lo <= hours + SLACK_MS / 3_600_000


def candidates(repo: SQLiteRepository, m: dict, before: dict, after: dict, taken: set[str]) -> tuple[list, int]:
    """(listings in `before` that fit mail `m` and are gone in `after`, all same item+size listings in `before`)."""
    rows = repo.query(
        # (market, item_key, time) index, not the whole batch: "+" keeps the planner off the batch index
        """SELECT o.auction_ref, o.item_key, o.quantity, o.unit_buyout, o.stack_buyout, o.time_left,
                  EXISTS (SELECT 1 FROM auction_observation x WHERE x.source='blizzard_api' AND x.market_id=o.market_id
                          AND x.auction_ref=o.auction_ref AND x.observed_at=? AND x.batch_id=?) stayed
           FROM auction_observation o WHERE o.market_id=? AND o.item_key>=? AND o.item_key<?
             AND o.observed_at=? AND +o.batch_id=? AND o.item_id=? AND o.quantity=?""",
        (after["observed_at"], after["batch_id"], m["market_id"], str(m["item_id"]), f"{m['item_id']}}}",
         before["observed_at"], before["batch_id"], m["item_id"], m["quantity"]))
    same = len(rows)
    fit = []
    for r in rows:
        if r["stayed"] or not str(r["auction_ref"]).startswith("bz:") or r["auction_ref"] in taken:
            continue
        if m["kind"] == "sale":
            buy = r["stack_buyout"] if r["stack_buyout"] else (r["unit_buyout"] or 0) * r["quantity"]
            if m["gross"] is None or abs(buy - m["gross"]) > r["quantity"]:
                continue
        elif m["kind"] == "expired":
            if not _could_expire(r["time_left"], (m["occurred_at"] - before["observed_at"]) / 3_600_000):
                continue
        fit.append(dict(r))
    return fit, same


def match_history(repo: SQLiteRepository, now: int) -> dict:
    """Match mail not linked to a tracked auction. Returns counts of what this pass decided."""
    since = now - LOOKBACK_DAYS * 86_400_000
    mails = [dict(r) for r in repo.query(
        """SELECT mail_id, character_id, kind, occurred_at, market_id, item_id, quantity, gross FROM auction_mail
           WHERE kind IN ('sale','expired','cancelled') AND occurred_at>=? AND item_id IS NOT NULL AND market_id IS NOT NULL
             AND mail_id NOT IN (SELECT mail_id FROM own_auction_track WHERE mail_id IS NOT NULL)
             AND mail_id NOT IN (SELECT mail_id FROM own_auction_hist_match WHERE status IN ('matched','ambiguous','no_match','no_evidence'))
           ORDER BY occurred_at""", (since,))]
    taken = {f"bz:{r['auction_id']}" for r in repo.query("SELECT auction_id FROM own_auction_track")}
    taken |= {r["auction_ref"] for r in repo.query(
        "SELECT auction_ref FROM own_auction_hist_match WHERE status='matched' AND auction_ref IS NOT NULL")}
    counts = dict.fromkeys(FINAL + ("pending",), 0)
    for m in mails:
        lo, hi = _window(m["kind"], m["occurred_at"])
        pairs = [(b, a) for b, a in _batches(repo, m["market_id"], lo, hi) if a["observed_at"] - b["observed_at"] <= MAX_GAP_MS]
        fits, same = [], 0
        for b, a in pairs:
            f, s = candidates(repo, m, b, a, taken)
            fits += [(x, b) for x in f]
            same += s
        if not pairs:
            later = repo.one("SELECT 1 FROM ingest_batch WHERE market_id=? AND source='blizzard_api' AND complete=1 "
                             "AND observed_at>=? LIMIT 1", (m["market_id"], hi))
            # no snapshot after it yet (the next may still arrive) vs. nothing before it (pruned / never had)
            status = "pending" if (later is None and now < hi + PENDING_MS) else "no_evidence"
        elif not fits:
            status = "no_match"
        elif len(fits) > 1 or (m["kind"] == "cancelled" and same > 1):
            status = "ambiguous"
        else:
            status = "matched"
        ev: dict = {}
        ref = conf = None
        if status == "matched":
            ref = fits[0][0]["auction_ref"]
            ev = _evidence(repo, m["market_id"], ref, fits[0][1]["scope"], fits[0][0]["item_key"])
            conf = "high" if m["kind"] == "sale" else "medium"
            taken.add(ref)
        repo.conn.execute(
            """INSERT OR REPLACE INTO own_auction_hist_match (mail_id, character_id, market_id, item_id, quantity, outcome,
                 outcome_at, status, candidates, confidence, auction_ref, snap_scope, snap_seen, snap_first_at, snap_last_at,
                 snap_time_left, snap_unit, snap_floor, snap_gone_at, snap_class, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (m["mail_id"], m["character_id"], m["market_id"], m["item_id"], m["quantity"],
             {"sale": "sold", "expired": "expired", "cancelled": "cancelled"}[m["kind"]], m["occurred_at"], status,
             max(len(fits), same) if m["kind"] == "cancelled" else len(fits), conf, ref,
             ev.get("snap_scope"), ev.get("snap_seen"), ev.get("snap_first_at"), ev.get("snap_last_at"),
             ev.get("snap_time_left"), ev.get("snap_unit"), ev.get("snap_floor"), ev.get("snap_gone_at"),
             ev.get("snap_class"), now))
        repo.commit()                     # one mail at a time: never keep other writers waiting
        counts[status] += 1
    return counts


# Matches that count: unambiguous, and not (since) linked to a tracked auction by its id
USABLE = ("status='matched' AND mail_id NOT IN (SELECT mail_id FROM own_auction_track WHERE mail_id IS NOT NULL) "
          "AND auction_ref NOT IN (SELECT 'bz:' || auction_id FROM own_auction_track)")


def band_counts(repo: SQLiteRepository) -> dict[str, dict[str, int]]:
    """{band: {sold, cancelled, expired}} of the usable history matches in the early-removal bands."""
    out = {b: {"sold": 0, "cancelled": 0, "expired": 0} for b in ("early_near", "early_high")}
    for r in repo.query(f"""SELECT snap_class, outcome, COUNT(*) n FROM own_auction_hist_match WHERE {USABLE}
                            AND snap_class IN ('early_near','early_high') GROUP BY snap_class, outcome"""):
        out[r["snap_class"]][r["outcome"]] += r["n"]
    return out


def totals(repo: SQLiteRepository) -> dict:
    st = {r["status"]: r["n"] for r in repo.query("SELECT status, COUNT(*) n FROM own_auction_hist_match GROUP BY status")}
    u = repo.one(f"""SELECT COUNT(*) n, SUM(outcome='sold') sold, SUM(outcome='expired') expired,
                            SUM(outcome='cancelled') cancelled, SUM(confidence='high') high, SUM(snap_class IS NOT NULL) classified,
                            MIN(outcome_at) since FROM own_auction_hist_match WHERE {USABLE}""")
    return {"matched": u["n"] or 0, "sold": u["sold"] or 0, "expired": u["expired"] or 0,
            "cancelled": u["cancelled"] or 0, "high_confidence": u["high"] or 0, "classified": u["classified"] or 0,
            "since": u["since"], "ambiguous": st.get("ambiguous", 0), "no_match": st.get("no_match", 0),
            "no_evidence": st.get("no_evidence", 0), "pending": st.get("pending", 0),
            "superseded": max(0, st.get("matched", 0) - (u["n"] or 0))}


def confusion(repo: SQLiteRepository) -> list:
    return [dict(r) for r in repo.query(f"""SELECT snap_class, outcome, COUNT(*) n FROM own_auction_hist_match
                                            WHERE {USABLE} AND snap_class IS NOT NULL
                                            GROUP BY snap_class, outcome ORDER BY snap_class, outcome""")]


def item_counts(repo: SQLiteRepository, market_id: str, item_id: int, since: int) -> dict:
    """How many of your mails for one item and house are linked to snapshot evidence, by how."""
    ex = repo.one("""SELECT COUNT(*) n FROM own_auction_track t JOIN auction_mail m ON m.mail_id=t.mail_id
                     WHERE m.item_id=? AND m.market_id=? AND m.occurred_at>=?""", (item_id, market_id, since))["n"]
    hi = repo.one(f"""SELECT COUNT(*) n FROM own_auction_hist_match WHERE {USABLE} AND item_id=? AND market_id=?
                      AND outcome_at>=?""", (item_id, market_id, since))["n"]
    return {"exact_ids": ex or 0, "matched_from_history": hi or 0}


NOTE = ("Matched from history: your sale / expiry / cancellation mail from before your auctions carried ids, "
        "matched to the one Blizzard snapshot listing of the same item and stack size that vanished in the hour "
        "the mail says the auction ended (a sale must also match the price; an expiry must have been about to "
        "expire; a cancel must have been the only such listing). Only unambiguous matches are used; Blizzard "
        "snapshots are kept raw ~4 days, so older mail can't be matched.")
