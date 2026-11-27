"""Calibration samples from past play (market/history_match.py): mail from before auctions carried ids
matched to Blizzard snapshot listings, unambiguous matches only, kept apart from exact id matches.
SYNTHETIC snapshots and mail."""
import json

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.market import calibration as cal
from goldintel.market import history_match as hm
from goldintel.market.lifecycle import W_HIGH, W_NEAR
from goldintel.markets import canonical_market

H = 3_600_000
MIN = 60_000
T = 1_795_600_000_000
HORDE = "forever.us.pvp.horde"


def _snap(repo, t, auctions):
    doc = {"auctions": [{"id": a, "item": {"id": i}, "quantity": q, "buyout": b, "time_left": tl}
                        for a, i, q, b, tl in auctions]}
    IngestService(repo).import_bytes("blizzard_api", json.dumps(doc).encode(), market_id=HORDE, observed_at=t,
                                     scope="items")


def _mail(repo, cid, rows):
    for n, (kind, at, item, qty, gross) in enumerate(rows):
        repo.conn.execute(
            "INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, item_name, quantity, gross,"
            " fingerprint) VALUES (?,?,?,?,?,?,?,?,?)", (cid, kind, at, HORDE, item, "x", qty, gross, f"m{n}-{at}"))
    repo.commit()


def _world():
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    cid = repo.upsert_character("Tess", "us", faction="horde")
    comp = (50, 2589, 20, 1900, "VERY_LONG")               # a competitor that stays: the floor (95 each)
    _snap(repo, T, [comp, (301, 2589, 20, 2000, "LONG"), (302, 2589, 20, 2400, "MEDIUM"),
                    (401, 2592, 10, 500, "LONG"),
                    (501, 2592, 5, 300, "LONG"), (502, 2592, 5, 300, "LONG"),
                    (601, 4306, 20, 3000, "LONG"), (602, 4306, 20, 3000, "LONG")])
    _snap(repo, T + 60 * MIN, [comp, (302, 2589, 20, 2400, "MEDIUM"), (502, 2592, 5, 300, "LONG")])
    _snap(repo, T + 120 * MIN, [comp, (502, 2592, 5, 300, "LONG")])
    _mail(repo, cid, [
        ("sale", T + 90 * MIN, 2589, 20, 2000),        # 301 bought between T and T+60m (money ~1 h later)
        ("expired", T + 100 * MIN, 2589, 20, None),    # 302, MEDIUM at T+60m: could have expired by T+100m
        ("cancelled", T + 40 * MIN, 2592, 10, None),   # 401: the only stack of 10
        ("cancelled", T + 40 * MIN, 2592, 5, None),    # 501 or 502 look alike: ambiguous for a cancel
        ("sale", T + 90 * MIN, 4306, 20, 3000),        # 601 and 602 both gone at that price: ambiguous
        ("sale", T - 5 * H, 2589, 20, 2000),           # no snapshots around it
        ("sale", T + 4 * H, 2589, 20, 2000),           # no snapshot after it yet
    ])
    return repo, cid


def _status(repo):
    return {(r["item_id"], r["quantity"], r["outcome"], r["outcome_at"]): dict(r)
            for r in repo.query("SELECT * FROM own_auction_hist_match")}


def test_history_mail_matched_only_when_unambiguous():
    repo, _ = _world()
    out = hm.match_history(repo, T + 4 * H + 10 * MIN)
    st = _status(repo)
    sale = st[(2589, 20, "sold", T + 90 * MIN)]
    assert (sale["status"], sale["confidence"], sale["auction_ref"]) == ("matched", "high", "bz:301")
    assert (sale["snap_class"], sale["snap_floor"], sale["snap_unit"]) == ("early_near", 95, 100)
    exp = st[(2589, 20, "expired", T + 100 * MIN)]
    assert (exp["status"], exp["confidence"], exp["auction_ref"], exp["snap_class"]) == \
        ("matched", "medium", "bz:302", "ambiguous")
    assert st[(2592, 10, "cancelled", T + 40 * MIN)]["auction_ref"] == "bz:401"
    assert st[(2592, 5, "cancelled", T + 40 * MIN)]["status"] == "ambiguous"
    amb = st[(4306, 20, "sold", T + 90 * MIN)]
    assert amb["status"] == "ambiguous" and amb["candidates"] == 2 and amb["auction_ref"] is None
    assert st[(2589, 20, "sold", T - 5 * H)]["status"] == "no_evidence"
    assert st[(2589, 20, "sold", T + 4 * H)]["status"] == "pending"
    assert out == {"matched": 3, "ambiguous": 2, "no_match": 0, "no_evidence": 1, "pending": 1}
    # decided mails aren't looked at again; the pending one is retried (and gives up once it's old)
    again = hm.match_history(repo, T + 30 * H)
    assert again["matched"] == 0 and again["no_evidence"] == 1 and sum(again.values()) == 1


def test_wrong_price_or_time_left_is_not_a_match():
    repo, cid = _world()
    _mail(repo, cid, [("sale", T + 91 * MIN, 2589, 20, 2100)])           # nothing listed at 21s a stack
    repo.conn.execute("DELETE FROM auction_mail WHERE gross=2000 AND occurred_at=?", (T + 90 * MIN,))
    hm.match_history(repo, T + 5 * H)
    st = _status(repo)
    assert st[(2589, 20, "sold", T + 91 * MIN)]["status"] == "no_match"
    repo2, cid2 = _world()
    # an expiry at T+30m: 301 was LONG (2 h+ left) at T, so it couldn't have expired
    _mail(repo2, cid2, [("expired", T + 30 * MIN, 2589, 20, None)])
    hm.match_history(repo2, T + 5 * H)
    st2 = _status(repo2)
    assert st2[(2589, 20, "expired", T + 30 * MIN)]["status"] == "no_match"


def test_exact_id_matches_win_and_counts_stay_apart():
    repo, cid = _world()
    cal.refresh(repo, T + 5 * H)
    s = cal.summary(repo, T + 5 * H)
    assert s["history"]["matched"] == 3 and s["history"]["sold"] == 1 and s["history"]["high_confidence"] == 1
    assert s["history"]["ambiguous"] == 2 and s["totals"]["tracked"] == 0
    near = next(b for b in s["bands"] if b["band"] == "early_near")
    assert near["history"] == {"sold": 1, "cancelled": 1, "expired": 0, "n": 2} and near["n"] == 0
    assert near["in_use_source"] == "default" and near["in_use"] == W_NEAR
    # the addon later turns out to have tracked 301 by its id: that sample is exact now, not "history"
    repo.conn.execute("INSERT INTO own_auction_track (auction_id, character_id, house, market_id, item_id, quantity, "
                      "buyout, first_seen, last_seen, updated_at) VALUES (301, ?, 'f', ?, 2589, 20, 2000, ?, ?, 0)",
                      (cid, HORDE, T - H, T))
    assert hm.totals(repo)["matched"] == 2 and hm.totals(repo)["superseded"] == 1
    assert hm.band_counts(repo)["early_near"] == {"sold": 0, "cancelled": 1, "expired": 0}


def _hist(repo, band, sold, cancelled, start):
    for i in range(sold + cancelled):
        repo.conn.execute(
            "INSERT INTO own_auction_hist_match (mail_id, character_id, market_id, item_id, quantity, outcome, outcome_at,"
            " status, candidates, confidence, auction_ref, snap_class, updated_at) VALUES (?,1,?,2589,1,?,?,'matched',1,"
            "'high',?,?,0)", (start + i, HORDE, "sold" if i < sold else "cancelled", T, f"bz:{start + i}", band))


def _exact(repo, band, sold, cancelled, start):
    for i in range(sold + cancelled):
        repo.conn.execute("INSERT INTO own_auction_track (auction_id, character_id, house, market_id, item_id, quantity, "
                          "buyout, first_seen, last_seen, outcome, outcome_at, snap_class, updated_at) "
                          "VALUES (?,1,'f',?,2589,1,100,?,?,?,?,?,0)",
                          (start + i, HORDE, T, T, "sold" if i < sold else "cancelled", T + H, band))


def test_weights_use_history_matches_until_exact_ids_suffice():
    repo = SQLiteRepository()
    _exact(repo, "early_near", 4, 1, 1000)
    _hist(repo, "early_near", 10, 10, 5000)              # 14 sold / 11 cancelled together: enough
    cal.fit_weights(repo, T)
    wn, wh, info = cal.weights(repo)
    expect = (14 + cal.PRIOR_K * W_NEAR) / (25 + cal.PRIOR_K)
    assert abs(wn - expect) < 1e-3 and info["early_near"]["source"] == "with_history" and info["early_near"]["n"] == 25
    assert wh == W_HIGH and info["early_high"]["source"] == "default"
    exact = repo.one("SELECT * FROM demand_calibration WHERE scope='all' AND band='early_near'")
    assert exact["n"] == 5 and exact["used"] == 0             # the exact fit is untouched
    _exact(repo, "early_near", 15, 5, 2000)                   # now 19 sold / 6 cancelled with ids alone
    cal.fit_weights(repo, T)
    wn, _, info = cal.weights(repo)
    assert info["early_near"]["source"] == "exact_ids"
    assert abs(wn - (19 + cal.PRIOR_K * W_NEAR) / (25 + cal.PRIOR_K)) < 1e-3


def test_item_sales_reports_how_mail_is_linked():
    repo, _ = _world()
    cal.refresh(repo, T + 5 * H)
    d = cal.item_sales(repo, HORDE, "2589", T + 5 * H)
    assert d["sales"] == 3 and d["expired"] == 1                # every sale mail counts for sell-through
    assert d["linked"] == {"exact_ids": 0, "matched_from_history": 2}
