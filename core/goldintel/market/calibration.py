"""Demand calibration: what really happened to your own auctions, used to measure the demand
classifier and your share of sales.

The addon (0.10.7+) records your auctions with their auction ids every time an auction house is open
(own_auction, replaced on each import). Here each one is kept in own_auction_track and linked to:

  outcome   from your mail: the sale, expiry or cancellation mail for the same character, item and
            stack size in the time the auction could have ended (sale money arrives ~1 h after the
            sale); or "sold" when the addon saw it sold with the money waiting in the mailbox. A sale
            mail read after that (KI-25) is still linked to such an auction, which then takes the
            mail's time (outcome_source 'mail')
  evidence  the Blizzard snapshots carry the same id (bz:<auction id>): the last snapshot it was in,
            its time-left bucket and price against the cheapest listing there, and the next
            snapshot without it. The classifier's verdict for it (market/lifecycle.py rules):
            early_near / early_high (gone before it could have expired, near / 20%+ above the
            cheapest price), cancel_proven (a commodity priced above a cheaper unit that stayed),
            ambiguous (could have expired), too_far (snapshots more than 12 h apart)

From the labelled ones:
  weights   W_NEAR / W_HIGH are "the chance an early removal was a sale". Measured as
            sold / (sold + cancelled) per band, shrunk toward the default as if the default were
            PRIOR_K extra auctions, and used only once a band has MIN_BAND_N auctions with a known
            outcome. Until then the defaults (0.8 / 0.3) stay.
  share     your units sold / the estimated units sold at that house while you had the item listed.
            Replaces the assumed share for that item and house once MIN_SHARE_AUCTIONS auctions and
            MIN_SHARE_LISTED_H hours listed are behind it; clamped to SHARE_CLAMP. The assumed share is 25%, or
            less when the house has many listings of the item (demand.assumed_share: 1 / (listings + 1), never
            under SHARE_CLAMP's low end): an assumption, since sellers can't be told apart in Blizzard's data.
Every number is stored with the sample count behind it; the UI never shows one without the other.
"""
from __future__ import annotations

import math

from ..db.repository import SQLiteRepository
from .lifecycle import BUCKET_H, HIGH_RATIO, MAX_GAP_MS, W_HIGH, W_NEAR

MIN_BAND_N = 20                  # labelled early removals in a band before its fitted weight is used
PRIOR_K = 10                     # the default counts as this many auctions in the fit
MIN_SHARE_AUCTIONS = 10          # your auctions of the item at that house with a known outcome
MIN_SHARE_LISTED_H = 24.0        # hours you had it listed
SHARE_CLAMP = (0.02, 0.9)
SHARE_WINDOW_DAYS = 14
SALE_MAIL_DELAY_MS = 65 * 60_000  # sale money arrives about an hour after the sale
# in-game mail is kept at most 30 days, so a sale mail for an addon-sold auction older than this can no
# longer arrive (KI-26): such tracks keep the addon's time and stop widening the mail look-back
LATE_LOOKBACK_MS = 31 * 86_400_000
SLACK_MS = 10 * 60_000            # mail times are +-1 min; saves are minutes apart
EXPIRY_TOL_MS = 45 * 60_000       # an expiry mail must arrive this close to the auction's end
DURATIONS_S = tuple(h * 3600 for h in (2, 8, 12, 24, 48))   # both C-01 outcomes (2/8/24 h or 12/24/48 h)
EVIDENCE_DAYS = 30
BANDS = {"early_near": W_NEAR, "early_high": W_HIGH}
Z80 = 1.2816


# ── tracking (called by the importer after own_auction is replaced) ─────────────────────────────
def track_owned(repo: SQLiteRepository, character_id: int, house: str, seen_at: int, now: int) -> int:
    """Fold the current own_auction rows of one character and house into own_auction_track."""
    rows = repo.query("SELECT * FROM own_auction WHERE character_id=? AND house=? AND auction_id IS NOT NULL",
                      (character_id, house))
    from .owned import commodity_status, resolve
    commodity = commodity_status(repo, {r["item_id"] for r in rows if not r.get("unit_price") and r["quantity"] > 1}, now)
    for r in rows:
        active = r["status"] != 1
        # the whole auction's buyout (a commodity row without a unit holds the per-unit amount; GI-031);
        # unknown: the amount as recorded
        buyout = resolve(r["buyout"], r["quantity"], r.get("unit_price"), commodity.get(r["item_id"]))["total"] or r["buyout"]
        repo.conn.execute(
            """INSERT INTO own_auction_track (auction_id, character_id, house, market_id, item_id, quantity, buyout,
                 first_seen, last_seen, last_active, time_left_s, first_time_left_s, seen_sold, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(auction_id) DO UPDATE SET
                 market_id=COALESCE(market_id, excluded.market_id),
                 first_time_left_s=CASE WHEN excluded.first_seen < first_seen THEN excluded.first_time_left_s ELSE first_time_left_s END,
                 first_seen=MIN(first_seen, excluded.first_seen),
                 time_left_s=CASE WHEN excluded.last_active IS NOT NULL AND (last_active IS NULL OR excluded.last_active > last_active)
                                  THEN excluded.time_left_s ELSE time_left_s END,
                 last_active=CASE WHEN excluded.last_active IS NOT NULL AND (last_active IS NULL OR excluded.last_active > last_active)
                                  THEN excluded.last_active ELSE last_active END,
                 buyout=CASE WHEN excluded.last_seen >= last_seen THEN excluded.buyout ELSE buyout END,
                 last_seen=MAX(last_seen, excluded.last_seen),
                 seen_sold=MAX(seen_sold, excluded.seen_sold),
                 gone_at=CASE WHEN gone_at IS NOT NULL AND gone_at <= excluded.last_seen THEN NULL ELSE gone_at END,
                 updated_at=excluded.updated_at""",
            (r["auction_id"], character_id, house, r["market_id"], r["item_id"], r["quantity"], buyout,
             seen_at, seen_at, seen_at if active else None, r["time_left_s"] if active else None,
             r["time_left_s"] if active else None, 0 if active else 1, now))
    ids = [r["auction_id"] for r in rows]
    not_in = f" AND auction_id NOT IN ({','.join('?' * len(ids))})" if ids else ""
    cur = repo.conn.execute(
        f"""UPDATE own_auction_track SET gone_at=?, updated_at=? WHERE character_id=? AND house=? AND gone_at IS NULL
            AND last_seen < ?{not_in}""", (seen_at, now, character_id, house, seen_at, *ids))
    return len(rows) + cur.rowcount


# ── snapshot evidence ──────────────────────────────────────────────────────────────────────────
def classify_own(tl: str | None, gap_ms: int, unit: int | None, floor: int | None, surv_floor: int | None,
                 commodity: bool) -> str:
    """The classifier's verdict (market/lifecycle.py rules) for one auction gone between two snapshots."""
    if gap_ms <= 0 or gap_ms > MAX_GAP_MS:
        return "too_far"
    lo = BUCKET_H.get(tl or "", (0.0, 0.5))[0]
    if lo < gap_ms / 3_600_000:
        return "ambiguous"
    if commodity and surv_floor is not None and unit and unit > surv_floor:
        return "cancel_proven"
    if floor and unit and unit > HIGH_RATIO * floor:
        return "early_high"
    return "early_near"


def gather_evidence(repo: SQLiteRepository, now: int) -> int:
    """Look up each recent tracked auction in the Blizzard snapshots, by (snapshot, auction id): the raw
    listings' index is (batch_id, auction_ref), so every lookup is a direct probe, never a table scan.
    Commits as it goes, so other writers (imports, syncs, the cart) are never kept waiting."""
    todo = repo.query("SELECT auction_id, market_id, first_seen FROM own_auction_track WHERE snap_gone_at IS NULL "
                      "AND (snap_class IS NULL OR snap_class<>'too_far') AND first_seen>=?",
                      (now - EVIDENCE_DAYS * 86_400_000,))
    if not todo:
        return 0
    # the snapshots that can hold them: posted at most 2 days before the addon first saw them (48 h auctions)
    since = min(int(t["first_seen"] or now) for t in todo) - 2 * 86_400_000
    batches = repo.query("SELECT batch_id, market_id, scope, observed_at FROM ingest_batch WHERE source='blizzard_api' "
                         "AND observed_at>=? ORDER BY observed_at", (since,))
    if not batches:
        return 0
    refs = [f"bz:{t['auction_id']}" for t in todo]
    seen: dict[str, list[dict]] = {}
    for bt in batches:
        for i in range(0, len(refs), 400):
            chunk = refs[i:i + 400]
            for r in repo.query(
                    f"SELECT auction_ref, item_key, quantity, unit_buyout, time_left FROM auction_observation "
                    f"WHERE batch_id=? AND auction_ref IN ({','.join('?' * len(chunk))})", (bt["batch_id"], *chunk)):
                seen.setdefault(r["auction_ref"], []).append(
                    {**dict(r), "batch_id": bt["batch_id"], "market_id": bt["market_id"], "scope": bt["scope"],
                     "observed_at": bt["observed_at"]})
    # Every read first (no write transaction is open while the probes run: on a database without the
    # (batch_id, auction_ref) index one probe took ~1.4 s, and the write lock used to be held across
    # them, GI-017/GI-019), then all the updates in one short transaction.
    if repo.conn.in_transaction:
        repo.commit()
    updates = []
    for t in todo:
        rows = seen.get(f"bz:{t['auction_id']}")
        if not rows:
            continue
        last = rows[-1]
        nxt = repo.one("""SELECT batch_id, observed_at FROM ingest_batch WHERE market_id=? AND source='blizzard_api'
                          AND scope=? AND complete=1 AND status='ok' AND observed_at>? ORDER BY observed_at LIMIT 1""",
                       (last["market_id"], last["scope"], last["observed_at"]))
        floor = repo.one("SELECT MIN(unit_buyout) m FROM auction_observation WHERE market_id=? AND item_key=? "
                         "AND observed_at=? AND batch_id=?",
                         (last["market_id"], last["item_key"], last["observed_at"], last["batch_id"]))["m"]
        cls = gone = None
        if nxt is not None:
            gone = nxt["observed_at"]
            surv = None
            if last["scope"] == "commodities":
                surv = repo.one(
                    """SELECT MIN(a.unit_buyout) m FROM auction_observation a WHERE a.market_id=? AND a.item_key=?
                       AND a.observed_at=? AND a.batch_id=? AND EXISTS (SELECT 1 FROM auction_observation b
                         WHERE b.batch_id=? AND b.auction_ref=a.auction_ref)""",
                    (last["market_id"], last["item_key"], last["observed_at"], last["batch_id"], nxt["batch_id"]))["m"]
            cls = classify_own(last["time_left"], gone - last["observed_at"], last["unit_buyout"], floor, surv,
                               last["scope"] == "commodities")
        updates.append((last["market_id"], last["scope"], len(rows), last["observed_at"], last["time_left"],
                        last["unit_buyout"], floor, gone, cls, now, t["auction_id"]))
    _write(repo, "calibration: evidence",
           """UPDATE own_auction_track SET snap_market=?, snap_scope=?, snap_seen=?, snap_last_at=?, snap_time_left=?,
                snap_unit=?, snap_floor=?, snap_gone_at=?, snap_class=?, updated_at=? WHERE auction_id=?""", updates)
    return len(updates)


def _write(repo: SQLiteRepository, what: str, sql: str, rows: list[tuple], before: str | None = None) -> None:
    """One short write transaction (optionally a statement first, e.g. a DELETE) in a background write
    turn (writer.py): computed rows in, commit, done. Nothing is read while it is open."""
    if not rows and before is None:
        return
    from ..writer import background
    if repo.conn.in_transaction:
        repo.commit()
    with background(what, conn=repo.conn):
        try:
            if before is not None:
                repo.conn.execute(before)
            if rows:
                repo.conn.executemany(sql, rows)
            repo.commit()
        except BaseException:
            repo.conn.rollback()
            raise


# ── outcomes from mail ───────────────────────────────────────────────────────────────────────────
def _expected_end(a: dict) -> int | None:
    """When the auction ends, from its last active sighting; None when unknown. A time left of 0 is the
    addon's "no value" fallback (AHButton.lua), not "ends now" (KI-30), as in _post_time (KI-24)."""
    if a["last_active"] is not None and a["time_left_s"] is not None and a["time_left_s"] > 0:
        return a["last_active"] + a["time_left_s"] * 1000
    return None


def _candidate_cost(a: dict, m: dict) -> float | None:
    """How well a mail fits an auction (lower is better), or None if it can't be its outcome."""
    t, kind = m["occurred_at"], m["kind"]
    if a["seen_sold"] and kind != "sale":
        return None
    start = (a["last_active"] if a["last_active"] is not None else a["first_seen"]) - SLACK_MS
    end_auction = _expected_end(a)
    if a["seen_sold"]:
        end = a["last_seen"] + SALE_MAIL_DELAY_MS + SLACK_MS
    else:
        # unknown end: the longest listing length in force (not a fixed 24 h, which cut a 48 h listing off)
        longest_end = a["first_seen"] + max(DURATIONS_S) * 1000
        end = (end_auction if end_auction is not None else longest_end) + SALE_MAIL_DELAY_MS + SLACK_MS
    if a["gone_at"] is not None:
        end = min(end, a["gone_at"] + SALE_MAIL_DELAY_MS + SLACK_MS)
    if not (start <= t <= end):
        return None
    if kind == "expired":
        if end_auction is None:
            # KI-30: end unknown: no 45 min test; the longest listing length and the snapshots bracket the
            # removal. Costlier than any known-end fit (> EXPIRY_TOL_MS), so those claim their mails first.
            if t > a["first_seen"] + max(DURATIONS_S) * 1000 + SLACK_MS:
                return None
            lo, hi = a["snap_last_at"], a["snap_gone_at"]
            if (lo is not None and t < lo - SLACK_MS) or (hi is not None and t > hi + SLACK_MS):
                return None
            out = max(0, lo - t) if lo is not None else 0
            out += max(0, t - hi) if hi is not None else 0
            return EXPIRY_TOL_MS + 1 + out
        cost = abs(t - end_auction)
        if cost > EXPIRY_TOL_MS:
            return None
        return cost
    if kind == "cancelled" and end_auction is not None and t > end_auction + SLACK_MS:
        return None
    # the event happened between the last snapshot with it and the first without it
    lo, hi = a["snap_last_at"], a["snap_gone_at"]
    ev = t - (SALE_MAIL_DELAY_MS if kind == "sale" else 0)
    cost = 0.0
    if lo is not None and ev < lo - SLACK_MS:
        cost += lo - ev
    if hi is not None and ev > hi + SLACK_MS:
        cost += ev - hi
    # (rows tracked before GI-031 was resolved may hold a commodity's per-unit amount as the buyout)
    if kind == "sale" and m["gross"] is not None and m["gross"] not in (a["buyout"], a["buyout"] * a["quantity"]):
        cost += 60_000                      # bought at a bid, or a different auction of the same size
    return cost


def _exact_price(a: dict, m: dict) -> bool:
    return m["gross"] is not None and m["gross"] in (a["buyout"], a["buyout"] * a["quantity"])


def _late_sale_links(tracks: list[dict], mails: list[dict], now: int) -> list[tuple]:
    """KI-25: tracks the addon saw sold earlier (outcome_source 'addon', no mail) paired with a sale mail
    read later: the mail gives the sale its real time. Only an unambiguous pair is linked: when several
    tracks fit one mail (or several mails one track) the exact gross/buyout match decides, else nothing."""
    by: dict[tuple, list] = {}
    for m in mails:
        by.setdefault((m["character_id"], m["item_id"], m["quantity"]), []).append(m)
    fits_m: dict[int, list] = {}
    fits_a: dict[int, list] = {}
    for a in tracks:
        for m in by.get((a["character_id"], a["item_id"], a["quantity"]), ()):
            if m["market_id"] and a["market_id"] and m["market_id"] != a["market_id"]:
                continue
            if _candidate_cost(a, m) is not None:
                fits_m.setdefault(m["mail_id"], []).append(a)
                fits_a.setdefault(a["auction_id"], []).append(m)

    def narrow(items: list, other: dict, price) -> list:
        exact = [x for x in items if price(x, other)]
        return items if len(items) == 1 else exact

    out = []
    for m in mails:
        cands = narrow(fits_m.get(m["mail_id"], []), m, lambda a, mm: _exact_price(a, mm))
        if len(cands) != 1:
            continue
        a = cands[0]
        back = narrow(fits_a[a["auction_id"]], a, lambda mm, aa: _exact_price(aa, mm))
        if len(back) == 1 and back[0]["mail_id"] == m["mail_id"]:
            out.append((m["occurred_at"], m["mail_id"], now, a["auction_id"]))
    return out


def match_outcomes(repo: SQLiteRepository, now: int) -> int:
    """Link tracked auctions without an outcome to their sale / expiry / cancellation mail
    (one mail per auction; the closest fits are taken first). A second pass offers the sale mails left
    over to auctions the addon saw sold earlier (outcome_source 'addon', no mail): a unique fit makes
    the mail the outcome source and re-dates the sale to the mail time (KI-25)."""
    open_ = [dict(r) for r in repo.query("SELECT * FROM own_auction_track WHERE outcome IS NULL")]
    # seen sold by the addon in an earlier run, its sale mail not linked yet (KI-25), within the mail's life (KI-26)
    late = [dict(r) for r in repo.query("SELECT * FROM own_auction_track WHERE outcome='sold' "
                                        "AND outcome_source='addon' AND mail_id IS NULL AND last_seen>=?",
                                        (now - LATE_LOOKBACK_MS,))]
    if not open_ and not late:
        return 0
    since = min(a["first_seen"] for a in open_ + late) - SLACK_MS
    mails = [dict(r) for r in repo.query(
        """SELECT mail_id, character_id, kind, occurred_at, market_id, item_id, quantity, gross FROM auction_mail
           WHERE kind IN ('sale','expired','cancelled') AND occurred_at>=? AND item_id IS NOT NULL
           AND mail_id NOT IN (SELECT mail_id FROM own_auction_track WHERE mail_id IS NOT NULL)""", (since,))]
    by: dict[tuple, list] = {}
    for m in mails:
        by.setdefault((m["character_id"], m["item_id"], m["quantity"]), []).append(m)
    pairs = []
    for a in open_:
        for m in by.get((a["character_id"], a["item_id"], a["quantity"]), ()):
            if m["market_id"] and a["market_id"] and m["market_id"] != a["market_id"]:
                continue
            c = _candidate_cost(a, m)
            if c is not None:
                pairs.append((c, m["occurred_at"], a["auction_id"], m))
    pairs.sort(key=lambda p: (p[0], p[1], p[2]))
    used_a, used_m = set(), set()
    by_mail, by_addon = [], []
    for _, _, aid, m in pairs:
        if aid in used_a or m["mail_id"] in used_m:
            continue
        used_a.add(aid)
        used_m.add(m["mail_id"])
        outcome = {"sale": "sold", "expired": "expired", "cancelled": "cancelled"}[m["kind"]]
        by_mail.append((outcome, m["occurred_at"], m["mail_id"], now, aid))
    # seen sold by the addon (money waiting) but its mail not read yet
    for a in open_:
        if a["auction_id"] not in used_a and a["seen_sold"]:
            by_addon.append((a["last_seen"], now, a["auction_id"]))
    relink = _late_sale_links(late, [m for m in mails if m["kind"] == "sale" and m["mail_id"] not in used_m], now)
    _write(repo, "calibration: outcomes", "UPDATE own_auction_track SET outcome=?, outcome_source='mail', outcome_at=?, "
           "mail_id=?, updated_at=? WHERE auction_id=?", by_mail)
    _write(repo, "calibration: late sale mails", "UPDATE own_auction_track SET outcome_source='mail', outcome_at=?, "
           "mail_id=?, updated_at=? WHERE auction_id=? AND outcome='sold' AND outcome_source='addon' "
           "AND mail_id IS NULL", relink)
    _write(repo, "calibration: outcomes", "UPDATE own_auction_track SET outcome='sold', outcome_source='addon', "
           "outcome_at=?, updated_at=? WHERE auction_id=?", by_addon)
    return len(by_mail) + len(by_addon) + len(relink)


# ── fitting ──────────────────────────────────────────────────────────────────────────────────────
def fit_band(sold: int, cancelled: int, w0: float) -> tuple[float, float, float]:
    """Posterior mean and 80% range of "an early removal in this band was a sale", with the default
    worth PRIOR_K auctions (Beta prior)."""
    a = sold + PRIOR_K * w0
    b = cancelled + PRIOR_K * (1 - w0)
    m = a / (a + b)
    sd = math.sqrt(m * (1 - m) / (a + b + 1))
    return m, max(0.0, m - Z80 * sd), min(1.0, m + Z80 * sd)


def fit_weights(repo: SQLiteRepository, now: int) -> dict:
    counts = {b: {"sold": 0, "cancelled": 0, "expired": 0} for b in BANDS}
    for r in repo.query("""SELECT snap_class, outcome, COUNT(*) n FROM own_auction_track
                           WHERE outcome IS NOT NULL AND snap_class IN ('early_near','early_high')
                           GROUP BY snap_class, outcome"""):
        counts[r["snap_class"]][r["outcome"]] += r["n"]
    out = {}
    rows = []
    for band, w0 in BANDS.items():
        c = counts[band]
        n = c["sold"] + c["cancelled"] + c["expired"]
        w, lo, hi = fit_band(c["sold"], c["cancelled"], w0)
        used = 1 if c["sold"] + c["cancelled"] >= MIN_BAND_N else 0
        rows.append(("all", band, round(w, 4), w0, n, c["sold"], c["cancelled"], c["expired"],
                     round(lo, 4), round(hi, 4), used, now))
        out[band] = {"w": round(w, 4), "n": n, "used": bool(used)}
    # exact id matches plus the unambiguous matches from past mail (market/history_match.py): stored
    # as scope 'with_history', used only while the exact fit alone has too few samples
    from .history_match import band_counts
    hist = band_counts(repo)
    for band, w0 in BANDS.items():
        c, hc = counts[band], hist[band]
        s_, ca, ex = c["sold"] + hc["sold"], c["cancelled"] + hc["cancelled"], c["expired"] + hc["expired"]
        w, lo, hi = fit_band(s_, ca, w0)
        used = 1 if s_ + ca >= MIN_BAND_N else 0
        rows.append(("with_history", band, round(w, 4), w0, s_ + ca + ex, s_, ca, ex,
                     round(lo, 4), round(hi, 4), used, now))
        out[band]["with_history"] = {"w": round(w, 4), "n": s_ + ca + ex, "history_n": sum(hc.values()),
                                     "used": bool(used)}
    _write(repo, "calibration: weights", "INSERT OR REPLACE INTO demand_calibration VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    return out


def weights(repo: SQLiteRepository) -> tuple[float, float, dict]:
    """(w_near, w_high, info) for the classifier: the fitted weight of a band once it has
    MIN_BAND_N labelled auctions, the default otherwise."""
    rows = {r["band"]: r for r in repo.query("SELECT * FROM demand_calibration WHERE scope='all'")}
    hrows = {r["band"]: r for r in repo.query("SELECT * FROM demand_calibration WHERE scope='with_history'")}
    w = {}
    for band, w0 in BANDS.items():
        r, hr = rows.get(band), hrows.get(band)
        if r and r["used"] and r["w"] is not None:
            w[band] = (r["w"], r["n"], "exact_ids")
        elif hr and hr["used"] and hr["w"] is not None:
            w[band] = (hr["w"], hr["n"], "with_history")      # exact ids + matched from history
        else:
            w[band] = (w0, None, "default")
    info = {b: {"w": v[0], "n": v[1], "calibrated": v[1] is not None, "source": v[2]} for b, v in w.items()}
    return w["early_near"][0], w["early_high"][0], info


def factors(repo: SQLiteRepository) -> dict:
    """The measured weights as read-time calibration factors for the demand estimate (demand._calibrate_rows):
      bands          near / high: the weight in use, the default, the labelled auctions behind it (n; None while
                     the default is in use), measured (true only with MIN_BAND_N+ labelled auctions), source
      shared_factor  what a shared-data day of a single-unit item is scaled by: measured near weight / default,
                     never above 1 (shared days are classified with the defaults; only a LOWER measured weight is
                     applied to them), and exactly 1.0 while the near weight is not measured.
    With no outcomes of your own this is the defaults and factor 1.0: nothing changes. Never raises."""
    bands: dict[str, dict] = {"near": {"w": W_NEAR, "default": W_NEAR, "n": None, "measured": False, "source": "default"},
             "high": {"w": W_HIGH, "default": W_HIGH, "n": None, "measured": False, "source": "default"}}
    try:
        _wn, _wh, raw = weights(repo)
        for band, key in (("early_near", "near"), ("early_high", "high")):
            r = raw.get(band) or {}
            if r.get("calibrated"):
                bands[key].update({"w": r["w"], "n": r["n"], "measured": True, "source": r.get("source")})
    except Exception as e:  # noqa: BLE001 - no calibration table (an older database): the defaults
        import logging
        logging.getLogger(__name__).debug("calibration factors: defaults used (%s)", e)
    near = bands["near"]
    return {"bands": bands, "min_band_n": MIN_BAND_N,
            "shared_factor": min(1.0, near["w"] / near["default"]) if near["measured"] else 1.0}


# ── your share of sales ──────────────────────────────────────────────────────────────────────────
def candidate_durations(repo=None) -> tuple[tuple[int, ...], str]:
    """The listing lengths (seconds) a posted auction can have (GB-061): the duration table (market/durations.py).
    While it is only assumed (in-client check C-01 open), both possible tables count: 2/8/24 h (assumed) and
    12/24/48 h (the retail family), so a listing seen with 40 h left is dated as a 48 h one, not 16 h into the
    future. Once the client (or the user) settled the table, only its hours."""
    from . import durations
    tab = durations.table(repo)
    hrs = set(tab["hours"].values())
    if tab["source"] == "assumed":
        hrs |= set(durations.ASSUMED_HOURS.values()) | set(durations.LEGACY_HOURS.values())
    return tuple(sorted(h * 3600 for h in hrs)), tab["source"]


def _post_time(a: dict, durations_s: tuple[int, ...] = DURATIONS_S) -> int:
    """When the auction was posted: first seen + (time left then - its listing length), the listing length
    being the shortest candidate that holds that much time left. More time left than the longest candidate:
    not a known length, so first seen (never a post time after it was seen). No time left, or 0 or less, is
    "unrecorded", not "about to expire": the addon writes 0 when the client gave no timeLeftSeconds
    (AHButton.lua `tonumber(a.timeLeftSeconds) or 0`), and alerts.auction_ends reads 0/None the same way (KI-24)."""
    tl = a["first_time_left_s"]
    if tl is None or tl <= 0:
        return a["first_seen"]
    dur = next((d for d in durations_s if d >= tl), None)
    if dur is None:
        return a["first_seen"]
    return a["first_seen"] + (tl - dur) * 1000


def _end_time(a: dict) -> int:
    t = a["outcome_at"]
    if a["outcome"] == "sold" and a["outcome_source"] == "mail":
        t -= SALE_MAIL_DELAY_MS
    return t


def _union_h(iv: list[tuple[int, int]]) -> float:
    tot, cur_s, cur_e = 0, None, None
    for s, e in sorted(iv):
        if e <= s:
            continue
        if cur_e is None or s > cur_e:
            if cur_e is not None:
                tot += cur_e - cur_s
            cur_s, cur_e = s, e
        else:
            cur_e = max(cur_e, e)
    if cur_e is not None:
        tot += cur_e - cur_s
    return tot / 3_600_000


def compute_shares(repo: SQLiteRepository, now: int) -> int:
    from .demand import estimate
    since = now - SHARE_WINDOW_DAYS * 86_400_000
    rows = [dict(r) for r in repo.query(
        "SELECT * FROM own_auction_track WHERE outcome IS NOT NULL AND market_id IS NOT NULL AND outcome_at>=?",
        (since,))]
    by: dict[tuple, list] = {}
    for a in rows:
        by.setdefault((a["market_id"], str(a["item_id"])), []).append(a)
    out = []
    durs, _src = candidate_durations(repo)          # learned client durations, or both tables (GB-061)
    for (mk, key), group in by.items():
        listed_h = _union_h([(max(since, _post_time(a, durs)), _end_time(a)) for a in group])
        sold = sum(a["quantity"] for a in group if a["outcome"] == "sold")
        d = estimate(repo, mk, key, now)
        est = d.get("units_per_day") if d else None
        share = over = None
        if est and est > 0 and listed_h > 0:
            raw = sold / (est * listed_h / 24)
            over = 1 if raw > 1 else 0
            share = round(min(SHARE_CLAMP[1], max(SHARE_CLAMP[0], raw)), 4)
        used = 1 if (share is not None and len(group) >= MIN_SHARE_AUCTIONS and listed_h >= MIN_SHARE_LISTED_H) else 0
        out.append((mk, key, share, used, len(group), sold, round(listed_h, 2), est, over or 0, now))
    # the estimates above read demand for every item: all of it before the table is replaced, at once
    _write(repo, "calibration: shares", "INSERT INTO demand_share VALUES (?,?,?,?,?,?,?,?,?,?)", out,
           before="DELETE FROM demand_share")
    return len(by)


def share_rows(repo: SQLiteRepository, market_id: str, keys=None) -> dict[str, dict]:
    if keys is not None and len(keys) == 1:
        from .prefetch import get
        pf = get(repo, market_id, next(iter(keys)))
        if pf is not None:                              # a loop over many items (market/prefetch.py)
            return pf.share_row(next(iter(keys)))
        rows = repo.query("SELECT * FROM demand_share WHERE market_id=? AND item_key=?", (market_id, next(iter(keys))))
    else:
        rows = repo.query("SELECT * FROM demand_share WHERE market_id=?", (market_id,))
    return {r["item_key"]: dict(r) for r in rows}


def share_basis(row: dict | None, default: float, competing: tuple[int, int] | None = None) -> tuple[float, dict]:
    """(share to size with, what it rests on). Measured only with enough samples (source "yours"); else, when
    `competing` = (listings of the item at the house, the day of that count) is known and an equal split with them
    is below the default, that split (source "listings": demand.assumed_share, an assumption: sellers are not
    identifiable in the Blizzard feed, listings are a proxy); else the default (source "default"). `label` says
    it in words. A measured share is never touched by the listing count."""
    if row and row["used"] and row["share"] is not None:
        return row["share"], {"source": "yours", "measured": row["share"], "auctions": row["auctions"],
                              "sold_units": row["sold_units"], "listed_h": row["listed_h"], "over": bool(row["over"]),
                              "label": "measured"}
    basis = {"source": "default", "measured": row["share"] if row else None,
             "auctions": row["auctions"] if row else 0, "sold_units": row["sold_units"] if row else 0,
             "listed_h": row["listed_h"] if row else 0.0, "over": bool(row["over"]) if row else False,
             "label": f"default {default:.0%}"}
    if competing is None:
        return default, basis
    from .demand import SHARE_FLOOR, assumed_share
    n, day = competing
    sh = assumed_share(n, default)
    basis.update({"listings": n, "listings_day": day, "default": default})
    if sh < default:
        basis.update({"source": "listings", "floor": SHARE_FLOOR, "floored": sh <= SHARE_FLOOR,
                      "label": f"assumed from {n} competing listings"})
    return sh, basis


# ── one pass ─────────────────────────────────────────────────────────────────────────────────────
def refresh(repo: SQLiteRepository, now: int) -> dict:
    """Evidence -> outcomes -> weights -> shares. Cheap (your auctions only); safe to run often."""
    ev = gather_evidence(repo, now)
    matched = match_outcomes(repo, now)
    repo.commit()
    from .history_match import match_history
    hist = match_history(repo, now)
    repo.commit()       # past mail without ids -> snapshot listings (unambiguous only)
    # an auction matched to an outcome before its snapshots arrived gets its evidence on the next pass
    fitted = fit_weights(repo, now)
    shares = compute_shares(repo, now)
    repo.commit()
    out = {"at": now, "evidence": ev, "matched": matched, "history": hist, "weights": fitted, "shares": shares}
    repo.set_setting("calibration.last", out)
    repo.commit()
    return out


def summary(repo: SQLiteRepository, now: int) -> dict:
    """Everything the Calibration card shows: weights with their samples, the classifier's verdicts
    against the real outcomes, and where the data stands."""
    from .demand import DEFAULT_SHARE, LISTINGS_MAX_AGE_DAYS, SHARE_FLOOR
    _, _, info = weights(repo)
    from . import history_match as hm
    cal = {r["band"]: dict(r) for r in repo.query("SELECT * FROM demand_calibration WHERE scope='all'")}
    calh = {r["band"]: dict(r) for r in repo.query("SELECT * FROM demand_calibration WHERE scope='with_history'")}
    hb = hm.band_counts(repo)
    bands = []
    for band, w0 in BANDS.items():
        r = cal.get(band) or {}
        rh = calh.get(band) or {}
        bands.append({"band": band, "default": w0, "fitted": r.get("w"), "lo80": r.get("lo80"), "hi80": r.get("hi80"),
                      "n": r.get("n", 0), "sold": r.get("sold", 0), "cancelled": r.get("cancelled", 0),
                      "expired": r.get("expired", 0), "used": bool(r.get("used")), "in_use": info[band]["w"],
                      "in_use_source": info[band]["source"],
                      "history": {"sold": hb[band]["sold"], "cancelled": hb[band]["cancelled"],
                                  "expired": hb[band]["expired"], "n": sum(hb[band].values())},
                      "with_history": {"fitted": rh.get("w"), "lo80": rh.get("lo80"), "hi80": rh.get("hi80"),
                                       "n": rh.get("n", 0), "used": bool(rh.get("used"))}})
    t = repo.one("""SELECT COUNT(*) tracked,
                      SUM(CASE WHEN outcome IS NOT NULL THEN 1 ELSE 0 END) labelled,
                      SUM(CASE WHEN outcome='sold' THEN 1 ELSE 0 END) sold,
                      SUM(CASE WHEN outcome='expired' THEN 1 ELSE 0 END) expired,
                      SUM(CASE WHEN outcome='cancelled' THEN 1 ELSE 0 END) cancelled,
                      SUM(CASE WHEN snap_seen>0 THEN 1 ELSE 0 END) in_snapshots,
                      SUM(CASE WHEN snap_class IS NOT NULL THEN 1 ELSE 0 END) classified,
                      MIN(first_seen) since FROM own_auction_track""")
    confusion = repo.query("""SELECT snap_class, outcome, COUNT(*) n FROM own_auction_track
                              WHERE snap_class IS NOT NULL GROUP BY snap_class, outcome ORDER BY snap_class, outcome""")
    sh = repo.one("SELECT COUNT(*) items, SUM(used) used FROM demand_share")
    return {"bands": bands, "totals": {k: (t[k] or 0) for k in t.keys() if k != "since"} | {"since": t["since"]},
            "confusion": confusion, "shares": {"items": sh["items"] or 0, "used": sh["used"] or 0},
            "history": hm.totals(repo) | {"confusion": hm.confusion(repo), "note": hm.NOTE,
                                          "shares_note": "Share of sales uses exact id matches only: the history "
                                                         "matches over-represent sales (a sale's price makes it "
                                                         "easier to match), which would bias a share upward."},
            "thresholds": {"min_band_n": MIN_BAND_N, "prior_k": PRIOR_K, "min_share_auctions": MIN_SHARE_AUCTIONS,
                           "min_share_listed_h": MIN_SHARE_LISTED_H, "share_clamp": list(SHARE_CLAMP),
                           "share_window_days": SHARE_WINDOW_DAYS, "default_share": DEFAULT_SHARE,
                           "share_floor": SHARE_FLOOR, "share_listings_max_age_days": LISTINGS_MAX_AGE_DAYS},
            "last": repo.get_setting("calibration.last"), "at": now}


def item_sales(repo: SQLiteRepository, market_id: str, item_key: str, now: int, days: int = 30) -> dict:
    """Your sell-through and average sale price of one item at one house (mail), and your share."""
    from .demand import DEFAULT_SHARE, competing_listings, estimate
    iid = int(str(item_key).split("|")[0].split(":")[0])
    since = now - days * 86_400_000
    r = repo.one("""SELECT SUM(CASE WHEN kind='sale' THEN 1 ELSE 0 END) sales,
                           SUM(CASE WHEN kind='sale' THEN quantity ELSE 0 END) sold_units,
                           SUM(CASE WHEN kind='sale' THEN gross ELSE 0 END) gross,
                           SUM(CASE WHEN kind='expired' THEN 1 ELSE 0 END) expired,
                           SUM(CASE WHEN kind='cancelled' THEN 1 ELSE 0 END) cancelled,
                           MIN(occurred_at) first_at, MAX(occurred_at) last_at
                    FROM auction_mail WHERE item_id=? AND market_id=? AND occurred_at>=?
                      AND kind IN ('sale','expired','cancelled')""", (iid, market_id, since))
    sales, exp_, canc = r["sales"] or 0, r["expired"] or 0, r["cancelled"] or 0
    ended = sales + exp_ + canc
    row = share_rows(repo, market_id, {str(iid)}).get(str(iid))
    # the same share the pages size with: measured, else assumed from the competing listings, else the default
    sh, basis = share_basis(row, DEFAULT_SHARE,
                            competing_listings(repo, market_id, [str(iid)], now // 86_400_000).get(str(iid)))
    d = estimate(repo, market_id, str(iid), now)
    try:
        from .history_match import item_counts
        linked = item_counts(repo, market_id, iid, since)
    except Exception:  # noqa: BLE001 - extra detail only
        linked = None
    from .demand import external_credits, external_keys
    xk = external_keys(d)        # TSM's figures shaped "estimated sales here": the marker and the credit (no key otherwise)
    return {**xk, **({"credits": external_credits([xk["demand_external"]])} if xk else {}),
            "market_id": market_id, "item_key": str(iid), "days": days, "auctions_ended": ended,
            "linked": linked,
            "sales": sales, "sold_units": r["sold_units"] or 0, "expired": exp_, "cancelled": canc,
            "sell_through": round(sales / ended, 3) if ended else None,
            "sell_through_ex_cancel": round(sales / (sales + exp_), 3) if sales + exp_ else None,
            "avg_sale_unit": round(r["gross"] / r["sold_units"]) if r["sold_units"] and r["gross"] else None,
            "first_at": r["first_at"], "last_at": r["last_at"],
            "share": sh, "share_basis": basis, "estimate_per_day": d.get("units_per_day") if d else None,
            "thresholds": {"min_share_auctions": MIN_SHARE_AUCTIONS, "min_share_listed_h": MIN_SHARE_LISTED_H},
            "share_note": ("Until your own share is measured it is assumed: an equal split with the listings of the item "
                           "at this house (1 / (listings + 1)), at most the default and at least the floor. Sellers are "
                           "not identifiable in Blizzard's data, so listings stand in for competitors."),
            "note": "From your auction mail at this house (sale, expiry and cancellation mails). Sell-through = "
                    "auctions sold / auctions ended (sold + expired + cancelled); the average is the sale price per "
                    "unit before the AH cut."}
