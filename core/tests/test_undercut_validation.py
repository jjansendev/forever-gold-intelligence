"""The undercut-model validation (market/undercut_validation.py, tools/undercut_validate.py). It never switches the
model on. Data: SYNTHETIC (every posting, rate and price is invented to exercise the code path)."""
from __future__ import annotations

import sys
from pathlib import Path

from goldintel.db.repository import SQLiteRepository
from goldintel.market import undercut_validation as uv

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from undercut_validate import main as cli_main, synthetic_postings  # noqa: E402

DAY = 86_400_000
M = "forever.us.pvp.horde"


def test_no_realised_postings_is_said_and_nothing_is_switched_on():
    r = uv.validate(SQLiteRepository(), 1_795_000_000_000, M)
    assert r["status"] == "no_realised_postings" and r["supported"] is None
    assert r["model_switched_on"] is False and "no realised postings" in r["verdict"]


def _c(ps):
    return {"realised": len(ps), "comparable": len(ps)}


def test_synthetic_truth_undercut_is_supported_by_the_rule():
    ps = synthetic_postings(truth="undercut")
    r = uv.compare(ps, _c(ps))
    assert r["status"] == "supported" and r["supported"] is True and r["model_switched_on"] is False
    lo, hi = r["days_to_sell"]["improvement_interval"]
    assert 0 < lo < hi and r["days_to_sell"]["mae_undercut"] < r["days_to_sell"]["mae_fixed"]


def test_synthetic_truth_fixed_is_not_supported():
    ps = synthetic_postings(truth="fixed")
    r = uv.compare(ps, _c(ps))
    assert r["status"] == "not_supported" and r["supported"] is False
    assert r["days_to_sell"]["improvement_interval"][1] < 0


def test_too_few_weeks_is_insufficient_not_a_verdict():
    ps = synthetic_postings(n_weeks=2, truth="undercut")
    r = uv.compare(ps, _c(ps))
    assert r["status"] == "insufficient" and r["supported"] is None


def test_the_interval_is_deterministic():
    ps = synthetic_postings(truth="undercut")
    assert uv.compare(ps, _c(ps))["days_to_sell"] == uv.compare(ps, _c(ps))["days_to_sell"]


def test_predict_needs_every_input_and_never_shortens_the_days():
    p = {"quantity": 2}
    assert uv.predict(p, None, 0.25, 0, {"known": True, "per_day": 1}, 1)["comparable"] is False
    assert "snapshot" in uv.predict(p, 5, 0.25, None, {"known": True, "per_day": 1}, 1)["why"]
    assert "undercut not measurable" in uv.predict(p, 5, 0.25, 3, {"known": False, "reason": "stale"}, 1)["why"]
    r = uv.predict(p, 5.0, 0.25, 3, {"known": True, "per_day": 2.0}, 1.0)
    assert r["comparable"] and r["days_undercut"] >= r["days_fixed"]
    assert abs(r["days_fixed"] - (3 / 5 + 2 / (5 * 0.25))) < 1e-9
    assert abs(r["days_undercut"] - (3 / 3 + 2 / (3 * 0.25))) < 1e-9
    assert r["p_expire_undercut"] >= r["p_expire_fixed"]


def test_collect_reads_tracked_postings_and_counts_what_it_cannot_use(monkeypatch):
    repo = SQLiteRepository()
    now = 20_000 * DAY
    rows = [(1, "sold", now - 5 * DAY, now - 4 * DAY, "mail"), (2, "expired", now - 5 * DAY, now - 4 * DAY, "mail"),
            (3, "cancelled", now - 5 * DAY, now - 5 * DAY + 3_600_000, "mail"), (4, "sold", now - 3 * DAY, now - 2 * DAY, "addon")]
    for aid, outcome, first, at, src in rows:
        repo.conn.execute("INSERT INTO own_auction_track (auction_id, character_id, house, market_id, item_id, quantity, "
                     "buyout, first_seen, last_seen, outcome, outcome_source, outcome_at, updated_at) "
                     "VALUES (?,1,'h',?,2589,2,1000,?,?,?,?,?,?)", (aid, M, first, first, outcome, src, at, now))
    from goldintel.market import demand as dm
    monkeypatch.setattr(dm, "estimate", lambda repo, m, k, t, days=14: {"sizing_per_day": 4.0, "share": 0.5})
    monkeypatch.setattr(uv, "_cheaper_at", lambda repo, p: None if p["auction_ref"] == "bz:4" else 1)
    from goldintel.market import selling
    monkeypatch.setattr(selling, "undercut_pressure", lambda repo, m, k, t: {"known": True, "per_day": 1.0})
    c = uv.collect(repo, now, M)
    assert c["counts"] == {"realised": 4, "cancelled": 1, "not_comparable": 1, "comparable": 2,
                           "why_not": {"no snapshot of the queue at posting time": 1}}
    sold = [p for p in c["postings"] if p["outcome"] == "sold"][0]
    assert abs(sold["actual_days"] - (DAY - uv.SALE_MAIL_DELAY_MS) / DAY) < 1e-9      # sale-mail delay taken off
    r = uv.compare(c["postings"], c["counts"])
    assert r["status"] == "insufficient" and r["counts"]["cancelled"] == 1


def test_cheaper_at_uses_the_snapshot_before_the_posting_without_its_own_auction():
    calls = []

    class R:
        def query(self, sql, args):
            calls.append(args)
            return [{"t": 900}] if "MAX(observed_at)" in sql else [{"n": 7}]
    p = {"market_id": M, "item_id": 5, "unit": 120, "posted_at": 1000, "auction_ref": "bz:9"}
    assert uv._cheaper_at(R(), p) == 7
    assert calls[1] == (M, "5", 900, 120, "bz:9")
    assert uv._cheaper_at(R(), {**p, "unit": None}) is None


def test_cli_prints_the_synthetic_comparison(capsys):
    assert cli_main(["--synthetic"]) == 0
    out = capsys.readouterr().out
    assert "SYNTHETIC" in out and "model switched on: False" in out and "90% week-block interval" in out
