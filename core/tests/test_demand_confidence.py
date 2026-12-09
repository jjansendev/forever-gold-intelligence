"""The demand estimate's confidence report and its calibration on the user's own outcomes
(market/demand.py annotate / explain, market/calibration.py factors). SYNTHETIC ids, prices and sales."""
import copy

from goldintel.db.repository import SQLiteRepository
from goldintel.market import calibration as cal
from goldintel.market import demand as dm
from goldintel.market.analysis import estimate_demand
from goldintel.market.demand import add_rows
from goldintel.market.history import epoch_day
from goldintel.market.lifecycle import FIELDS, W_NEAR
from goldintel.markets import canonical_market as cm

NOW = 1_795_000_000_000
H = 3_600_000
TODAY = epoch_day(NOW)
HERE = cm("us", "pvp", "horde")
M = HERE.market_id
GEAR, ORE = "9820001", "9820002"
OLD_KEYS = ("units_per_day", "lo80", "hi80", "prior_only", "mean_per_day", "sizing_per_day", "certain_per_day",
            "turnover_per_day", "cancels_per_day", "cleared_price", "label", "method", "snapshots", "span_days",
            "coverage", "caveat", "share", "share_basis")


def _repo():
    repo = SQLiteRepository()
    repo.upsert_market(HERE)
    return repo


def _demand_day(repo, key, day, sold, *, source="own", partial=0, stack=1, hours=24, gap_h=1, ambiguous=0):
    row = dict.fromkeys(FIELDS, 0)
    early = sold - partial
    pairs = max(1, hours // gap_h)
    row.update(sales_est=float(sold), sales_lo=partial, sales_hi=sold + ambiguous, partial=partial, early=early,
               ambiguous=ambiguous, events=max(1, early // stack) + (1 if partial else 0), span_ms=hours * H,
               pairs=pairs, rough_pairs=pairs if gap_h > 2 else 0, max_gap_ms=gap_h * H, sold_value=sold * 1000)
    add_rows(repo, M, day, source, {key: [row[f] for f in FIELDS]}, replace=True)


def _week(repo, key, sold, **kw):
    for d in range(6, -1, -1):
        _demand_day(repo, key, TODAY - d, sold, **kw)
    repo.commit()


def _labelled(repo, band, sold, cancelled, start=1000):
    for i in range(sold + cancelled):
        repo.conn.execute("INSERT INTO own_auction_track (auction_id, character_id, house, market_id, item_id, quantity, "
                          "buyout, first_seen, last_seen, outcome, outcome_at, snap_class, updated_at) "
                          "VALUES (?,1,'f',?,2589,1,100,?,?,?,?,?,0)",
                          (start + i, M, NOW, NOW, "sold" if i < sold else "cancelled", NOW + H, band))


# ── the report ───────────────────────────────────────────────────────────────────────────────────────────
def test_every_estimate_carries_trust_range_basis_coverage_and_caveats():
    repo = _repo()
    _week(repo, ORE, 400, partial=150, stack=20)
    d = dm.estimate(repo, M, ORE, NOW)
    for k in OLD_KEYS:
        assert k in d, k                                             # nothing that was there is gone
    assert d["trust"] == d["label"] == "good" and d["range80"] == [d["lo80"], d["hi80"]]
    assert d["basis"] == d["caveat"] and d["coverage_hours"] == d["coverage"]["hours"] == 168.0
    codes = [c["code"] for c in d["caveats"]]
    assert "includes_cancels" in codes and "share_assumed" in codes and "churn_suspect" not in codes
    assert all(set(c) == {"code", "text"} and c["text"] for c in d["caveats"])
    assert d["calibrated"] is False and d["churn_suspect"] is False
    # the house-wide read carries the same report
    em = dm.estimate_market(repo, M, NOW)[ORE]
    assert em["caveats"] == d["caveats"] and em["trust"] == "good" and em["range80"] == d["range80"]


def test_rough_and_poor_say_why_and_no_sale_seen_is_not_demand():
    repo = _repo()
    ROUGH, POOR, QUIET = "9820003", "9820004", "9820005"
    _week(repo, ROUGH, 30, gap_h=6)                                   # snapshots 6 h apart
    _demand_day(repo, POOR, TODAY, 3, hours=3)                        # three hours in all
    _week(repo, QUIET, 0)
    repo.commit()
    r, p, q = (dm.estimate(repo, M, k, NOW) for k in (ROUGH, POOR, QUIET))
    assert r["trust"] == "rough" and "6.0 h apart" in next(c["text"] for c in r["caveats"] if c["code"] == "coverage")
    assert p["trust"] == "poor" and "3 h of snapshots" in next(c["text"] for c in p["caveats"] if c["code"] == "coverage")
    assert q["prior_only"] and [c["code"] for c in q["caveats"]][0] == "prior_only"
    assert dm.explain(r).startswith("about ") and ", rough: snapshots about 6.0 h apart" in dm.explain(r)
    assert "poor: only 3 h of snapshots" in dm.explain(p)
    assert dm.explain(q).startswith("no sale seen in 168 h of snapshots") and "includes cancellations" not in dm.explain(q)


def test_explain_one_sentence_and_unknown_stays_unknown():
    repo = _repo()
    _week(repo, ORE, 400, partial=150, stack=20)
    d = dm.estimate(repo, M, ORE, NOW)
    s = dm.explain(d)
    assert s == (f"about {d['units_per_day']:.0f} a day (80% range {d['lo80']:.0f}-{d['hi80']:.0f}), good: about hourly "
                 "snapshots over 168 h this week; includes cancellations")
    assert "\n" not in s
    none = estimate_demand(repo, M, "9829999", NOW)                   # no snapshots at all
    assert none["units_per_day"] is None and none["trust"] == "unknown" and none["range80"] is None
    assert none["caveats"][0]["code"] == "unknown" and none["calibrated"] is False
    assert dm.explain(none).startswith("sales a day unknown: no snapshots")
    assert dm.explain(None).startswith("sales a day unknown")
    ub = dm.annotate({"units_per_day": 40.0, "method": "scan_churn_upper_bound", "label": "poor", "lo80": 0.0,
                      "hi80": 40.0, "span_days": 2.0, "caveat": "listings gone between your full scans"})
    assert ub["caveats"][0]["code"] == "upper_bound" and ub["coverage_hours"] == 48.0
    assert dm.explain(ub).startswith("at most about 40 a day, poor")
    # a churn-suspect estimate says so, with the lower number
    _week(repo, GEAR, 12)
    for day in range(TODAY - 6, TODAY + 1):
        repo.save_price_daily({"market_id": M, "item_key": GEAR, "day": day, "min_unit": 1, "p10_unit": 1,
                               "median_unit": 1, "mean_unit": 1, "max_unit": 1, "market_value": 1, "units_listed": 4,
                               "listings": 4, "snapshots": 4, "outliers_removed": 0, "sources": "blizzard_api",
                               "confidence": 0.8, "computed_at": NOW})
    repo.commit()
    g = dm.explain(dm.estimate(repo, M, GEAR, NOW))
    assert "rough: relisting suspected, more likely 8 a day or fewer" in g and g.endswith("includes cancellations")


def test_annotate_is_idempotent_and_never_changes_a_number():
    repo = _repo()
    _week(repo, ORE, 400, partial=150, stack=20)
    d = dm.estimate(repo, M, ORE, NOW)
    before = copy.deepcopy(d)
    assert dm.annotate(d) == before and dm.annotate(None) is None


# ── calibration ──────────────────────────────────────────────────────────────────────────────────────────
def test_no_outcomes_means_no_change_at_all():
    repo = _repo()
    _week(repo, GEAR, 6, source="repo")
    _week(repo, ORE, 400, source="repo", partial=150, stack=20)
    assert cal.factors(repo)["shared_factor"] == 1.0
    assert not any(b["measured"] for b in cal.factors(repo)["bands"].values())
    base = {k: dm.estimate(repo, M, k, NOW) for k in (GEAR, ORE)}
    rates = dm.rates_market(repo, M, NOW)
    for k, d in base.items():
        assert d["calibrated"] is False and d["calibration"]["shared_days_scaled"] == 0
        assert d["calibration"]["weights"]["near"] == {"w": W_NEAR, "default": W_NEAR, "n": None, "measured": False,
                                                       "source": "default"}
        # the numbers equal the plain posterior of the stored rows: no factor anywhere
        raw = dm.from_rows(dm.daily(repo, M, k, TODAY - 14, TODAY), TODAY)
        for f in ("units_per_day", "lo80", "hi80", "mean_per_day", "label"):
            assert d[f] == raw[f], (k, f)
    # outcomes under the stated minimum (MIN_BAND_N) change nothing either
    _labelled(repo, "early_near", 2, 10)
    cal.fit_weights(repo, NOW)
    repo.__dict__.pop("_demand_cal_memo", None)
    assert cal.factors(repo)["shared_factor"] == 1.0
    for k, d in base.items():
        again = dm.estimate(repo, M, k, NOW)
        assert {f: again[f] for f in OLD_KEYS} == {f: d[f] for f in OLD_KEYS}
        assert again["calibrated"] is False
    assert dm.rates_market(repo, M, NOW) == rates


def test_measured_lower_weight_scales_shared_days_of_single_unit_items_only():
    repo = _repo()
    OWN = "9820006"
    _week(repo, GEAR, 6, source="repo")                               # shared data: classified with the defaults
    _week(repo, OWN, 6, source="own")                                 # this computer's pairs: already fitted
    _week(repo, ORE, 400, source="repo", partial=150, stack=20)       # stackable: frontier and partial units
    before = {k: dm.estimate(repo, M, k, NOW) for k in (GEAR, OWN, ORE)}
    _labelled(repo, "early_near", 10, 30)                             # 40 labelled: you cancel far more than assumed
    cal.fit_weights(repo, NOW)
    repo.__dict__.pop("_demand_cal_memo", None)
    f = cal.factors(repo)
    w = (10 + cal.PRIOR_K * W_NEAR) / (40 + cal.PRIOR_K)
    assert f["bands"]["near"]["measured"] and f["bands"]["near"]["n"] == 40 and abs(f["shared_factor"] - w / W_NEAR) < 1e-3
    after = {k: dm.estimate(repo, M, k, NOW) for k in (GEAR, OWN, ORE)}
    g = after[GEAR]
    assert g["units_per_day"] < before[GEAR]["units_per_day"] and g["hi80"] <= before[GEAR]["hi80"]
    assert abs(g["mean_per_day"] / before[GEAR]["mean_per_day"] - f["shared_factor"]) < 0.06
    assert g["calibrated"] and g["calibration"]["shared_days_scaled"] == 7 and g["calibration"]["weights_in_number"]
    assert g["calibration"]["weights"]["near"]["n"] == 40 and g["calibration"]["min_band_n"] == cal.MIN_BAND_N
    assert "calibrated on your own auctions" in dm.explain(g)
    assert dm.estimate_market(repo, M, NOW)[GEAR]["units_per_day"] == g["units_per_day"]
    assert dm.rates_market(repo, M, NOW)[GEAR] == g["units_per_day"]
    # your own days were classified with your weights when they were paired: not scaled again
    assert after[OWN]["units_per_day"] == before[OWN]["units_per_day"] and after[OWN]["calibrated"]
    assert after[OWN]["calibration"]["shared_days_scaled"] == 0 and after[OWN]["calibration"]["own_days"] == 7
    # stackables keep their number, and say the measured weights are not in it
    o = after[ORE]
    assert o["units_per_day"] == before[ORE]["units_per_day"] and o["calibrated"] is False
    assert "calibration" in [c["code"] for c in o["caveats"]] and "default weights" in o["calibration"]["note"]


def test_a_higher_measured_weight_never_raises_shared_days():
    repo = _repo()
    _week(repo, GEAR, 6, source="repo")
    before = dm.estimate(repo, M, GEAR, NOW)
    _labelled(repo, "early_near", 40, 0)                              # everything you listed near the floor sold
    cal.fit_weights(repo, NOW)
    repo.__dict__.pop("_demand_cal_memo", None)
    f = cal.factors(repo)
    assert f["bands"]["near"]["w"] > W_NEAR and f["shared_factor"] == 1.0
    after = dm.estimate(repo, M, GEAR, NOW)
    assert after["units_per_day"] == before["units_per_day"] and after["calibrated"] is False
    assert "not in this number" in after["calibration"]["note"]


def test_measured_share_makes_it_calibrated_with_its_sample_counts():
    repo = _repo()
    _week(repo, ORE, 400, partial=150, stack=20)
    repo.conn.execute("INSERT INTO demand_share VALUES (?,?,?,?,?,?,?,?,?,?)", (M, ORE, 0.4, 1, 12, 300, 60.0, 400.0, 0, NOW))
    repo.commit()
    d = dm.estimate(repo, M, ORE, NOW)
    assert d["share"] == 0.4 and d["calibrated"] and d["calibration"]["share"] == {
        "measured": True, "auctions": 12, "listed_h": 60.0, "min_auctions": cal.MIN_SHARE_AUCTIONS,
        "min_listed_h": cal.MIN_SHARE_LISTED_H}
    assert "share_assumed" not in [c["code"] for c in d["caveats"]]
    # too few auctions (used = 0): the share stays assumed, and the estimate is not called calibrated
    repo.conn.execute("UPDATE demand_share SET used=0, auctions=3")
    repo.commit()
    d = dm.estimate(repo, M, ORE, NOW)
    assert d["calibrated"] is False and d["calibration"]["share"]["measured"] is False
    assert d["calibration"]["share"]["auctions"] == 3
