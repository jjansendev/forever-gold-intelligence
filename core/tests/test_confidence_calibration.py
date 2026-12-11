"""Confidence calibration (services/calibration.py): does confidence predict results? Replay and realised evidence,
the pure verdicts, the opt-in adjustment (off by default, realised evidence only) and migration 21
(trade_prediction.conf / conf_basis: NULL when the cart line carried no confidence, never 0)."""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from make_sample_db import build as make_db  # noqa: E402

from goldintel.api.server import App  # noqa: E402
from goldintel.cartcheck import clean_extra  # noqa: E402
from goldintel.db import repository as R  # noqa: E402
from goldintel.flipping import scorecard as sc  # noqa: E402
from goldintel.services import calibration as cal  # noqa: E402
from goldintel.services import track_record as tr  # noqa: E402

H = "forever.us.pvp.horde"
N = "forever.us.pvp.neutral"
DAY = 86_400_000


@pytest.fixture
def app(tmp_path):
    return App(make_db(str(tmp_path / "s.db")))


def _sig(day, conf, ret, base=None):
    return {"day": day, "conf": conf, "ret": ret, "base": base, "win": ret > 0}


def _signals(high, medium, low, days=10, per=3):
    """Synthetic replay-like signals: per day `per` signals in each bucket, returns spread around the given means."""
    out = []
    for d in range(days):
        for i in range(per):
            j = (i - 1) * 0.02 + (d % 3 - 1) * 0.01
            out += [_sig(d, 0.8, high + j), _sig(d, 0.55, medium + j), _sig(d, 0.2, low + j)]
    return out


# ── migration 21 ────────────────────────────────────────────────────────────────────────────────────────
def test_migration_21_is_additive_and_adds_nullable_conf_columns(tmp_path):
    assert R.LATEST_VERSION >= 21 and 21 in R.ADDITIVE_STEPS        # 22 (external_sales) followed
    repo = R.SQLiteRepository(str(tmp_path / "f.db"))
    cols = {r[1]: r for r in repo.conn.execute("PRAGMA table_info(trade_prediction)")}
    assert cols["conf"][2] == "REAL" and cols["conf"][3] == 0 and cols["conf_basis"][2] == "TEXT"
    R._m21_prediction_confidence(repo, "")                       # idempotent
    assert [r[1] for r in repo.conn.execute("PRAGMA table_info(trade_prediction)")].count("conf") == 1


def test_record_falls_back_before_migration_21():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE trade_prediction (k TEXT, created_at INTEGER, strategy TEXT, item_id INTEGER, buy_house TEXT, "
              "sell_house TEXT, qty INTEGER, buy_price INTEGER, sell_unit INTEGER, profit_unit INTEGER, basis TEXT, "
              "PRIMARY KEY (k, created_at))")

    class Repo:
        conn = c
    n = tr.record(Repo(), [{"k": "a", "added": 1, "id": 5, "q": 2, "price": 10, "sell": 20, "from": "horde", "to": "horde",
                            "group": "flip", "profit": 7, "rconf": 0.8}])
    assert n == 1 and c.execute("SELECT profit_unit FROM trade_prediction").fetchone() == (7,)


# ── recording the confidence a cart line carried ────────────────────────────────────────────────────────
def test_cart_line_records_the_page_confidence_or_null_never_zero(app):
    s = app.services()
    base = {"q": 2, "max": 342, "from": "neutral", "to": "horde", "group": "cross", "sell": 415, "price": 300, "profit": 50}
    lines = [{**base, "k": "c1", "id": 9000005, "name": "A", "rconf": 0.82},
             {**base, "k": "c2", "id": 9000003, "name": "B"}]            # priced by the page, no confidence sent
    app.dispatch("POST", "/api/cart", {}, json.dumps({"items": lines}).encode())
    rows = {r["k"]: r for r in s.repo.query("SELECT k, conf, conf_basis FROM trade_prediction")}
    assert rows["c1"]["conf"] == 0.82 and "recommendation confidence" in rows["c1"]["conf_basis"]
    assert rows["c2"]["conf"] is None and rows["c2"]["conf_basis"] is None


def test_conf_of_prefers_the_recommendation_then_the_buy_quote():
    assert tr.conf_of({"rconf": 0.5, "conf": 0.9})[0] == 0.5
    c, basis = tr.conf_of({"conf": 0.0, "basis": "last_seen"})
    assert c == 0.0 and "last_seen" in basis                     # a real figure of 0 from the trust model is kept
    assert tr.conf_of({}) == (None, None) and tr.conf_of({"rconf": 3})[0] is None and tr.conf_of({"conf": True}) == (None, None)


def test_clean_extra_validates_rconf():
    assert clean_extra({"rconf": "0.734"})["rconf"] == 0.734
    for bad in (None, "", -0.1, 1.5, "x", True):
        assert "rconf" not in clean_extra({"rconf": bad})


# ── the replay carries the confidence of each signal ────────────────────────────────────────────────────
def test_replay_signals_carry_their_confidence_and_share_the_memo(app):
    s = app.services()
    a = sc.replay_cached(s, H, 7)
    assert a is sc.replay_cached(s, H, 7) and "signals" in a
    for x in a["signals"]:
        assert 0 <= x["conf"] <= 1 and x["rule"] and isinstance(x["net_return"], float)
    n_groups = sum(len(g[0]) for g in a["groups"].values())
    assert n_groups == len(a["signals"])


def test_replay_signals_dedupe_rules_firing_on_the_same_item_and_day(monkeypatch):
    rep = {"signals": [{"rule": "flip_balanced", "day": 1, "item_key": "5", "conf": 0.6, "net_return": 0.1, "baseline": 0.0},
                       {"rule": "flip_rare", "day": 1, "item_key": "5", "conf": 0.6, "net_return": 0.1, "baseline": 0.0},
                       {"rule": "flip_rare", "day": 2, "item_key": "5", "conf": 0.3, "net_return": -0.1, "baseline": None}],
           "items": 1, "days": 120}
    monkeypatch.setattr(sc, "replay_cached", lambda svc, m, h: rep)
    sig, meta = cal.replay_signals(None, H, 7)
    assert len(sig) == 2 and meta["raw_signals"] == 3 and sig[0]["rules"] == ["flip_balanced", "flip_rare"]


# ── tables and verdicts ─────────────────────────────────────────────────────────────────────────────────
def test_well_ordered_confidence_says_so():
    t = cal.table(_signals(0.20, 0.05, -0.10), 20, predicted_note="none")
    assert [b["bucket"] for b in t["buckets"]] == ["High", "Medium", "Low"] and all(b["n"] == 30 for b in t["buckets"])
    assert {v["code"] for v in t["verdicts"].values()} == {"well_ordered"}
    assert "clearly" in t["verdicts"]["High"]["reason"]
    assert t["summary"]["mean_net"]["code"] == "yes"
    hm = next(x for x in t["tests"] if x["higher"] == "High" and x["lower"] == "Medium")
    assert hm["mean_net"] == pytest.approx(0.15) and hm["mean_net_ci90"][0] > 0
    assert t["buckets"][0]["mean_predicted_chance"] is None and t["buckets"][0]["predicted_chance_note"] == "none"


def test_high_doing_worse_than_low_is_overconfident_and_low_underconfident():
    t = cal.table(_signals(-0.10, 0.02, 0.15), 20, predicted_note="")
    assert t["verdicts"]["High"]["code"] == "overconfident" and "Low" in t["verdicts"]["High"]["reason"]
    assert t["verdicts"]["Low"]["code"] == "underconfident"
    assert t["summary"]["mean_net"]["code"] == "no"


def test_too_few_signals_claims_nothing():
    sig = _signals(0.2, 0.05, -0.1, days=2, per=3)                    # 6 per bucket
    t = cal.table(sig, 20, predicted_note="")
    assert {v["code"] for v in t["verdicts"].values()} == {"not_enough"}
    assert t["verdicts"]["High"]["reason"] == "6 of the 20 signals needed"
    assert t["summary"]["hit_rate"]["code"] == "not_enough"


def test_inverted_within_noise_is_not_enough_data_not_well_ordered():
    b = {"High": {"n": 30}, "Medium": {"n": 30}, "Low": {"n": 5}}
    tests = [{"higher": "High", "lower": "Medium", "hit_rate": -0.05, "hit_rate_ci90": [-0.2, 0.1],
              "mean_net": 0.01, "mean_net_ci90": [-0.05, 0.07]},
             {"higher": "High", "lower": "Low", "hit_rate": None, "hit_rate_ci90": None, "mean_net": None, "mean_net_ci90": None},
             {"higher": "Medium", "lower": "Low", "hit_rate": None, "hit_rate_ci90": None, "mean_net": None, "mean_net_ci90": None}]
    v = cal.verdicts(b, tests, 20)
    assert v["High"]["code"] == "not_enough" and "within the noise" in v["High"]["reason"]
    assert v["Medium"]["code"] == "not_enough" and v["Low"]["code"] == "not_enough"


def test_a_lone_bucket_has_nothing_to_compare_with():
    t = cal.table([_sig(d % 5, 0.5, 0.1) for d in range(25)], 20, predicted_note="")
    assert t["verdicts"]["Medium"]["code"] == "not_enough" and "compare" in t["verdicts"]["Medium"]["reason"]


def test_diff_ci_is_deterministic_and_needs_days():
    a = [(d, 0.1 + d * 0.01) for d in range(10)]
    b = [(d, 0.0 + d * 0.01) for d in range(10)]
    assert cal._diff_ci(a, b) == cal._diff_ci(a, b) and cal._diff_ci(a, b)[0] > 0
    assert cal._diff_ci([(1, 0.1)] * 6, [(1, 0.0)] * 6) is None     # one day: nothing to resample
    assert cal._diff_ci(a[:3], b) is None


def test_deciles_bin_by_tenth():
    t = cal.table(_signals(0.2, 0.05, -0.1), 20, predicted_note="")
    assert [d["bucket"] for d in t["deciles"]] == ["0.2-0.3", "0.5-0.6", "0.8-0.9"] and t["deciles_shown"]


# ── realised evidence ───────────────────────────────────────────────────────────────────────────────────
def _mail(repo, kind, market, item, qty, gross, at, i):
    cid = repo.upsert_character("Seller", "us", faction="horde")
    repo.conn.execute("""INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, item_name, quantity,
                         gross, cut, net, counterparty, fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (cid, kind, at, market, item, "x", qty, gross, int(gross * 0.05) if kind == "sale" else 0,
                       int(gross * 0.95) if kind == "sale" else None, "B", f"cal{i}"))


def test_realised_outcomes_bucket_by_recorded_confidence_and_skip_unknown(app):
    s = app.services()
    now = s.clock()
    ins = ("INSERT INTO trade_prediction (k, created_at, strategy, item_id, buy_house, sell_house, qty, buy_price, sell_unit, "
           "profit_unit, basis, conf, conf_basis) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)")
    s.repo.conn.execute(ins, ("a", now - 5 * DAY, "flip", 9000005, "horde", "horde", 2, 100, 150, 40, "x", 0.8, "test"))
    s.repo.conn.execute(ins, ("b", now - 4 * DAY, "flip", 9000003, "horde", "horde", 2, 100, 150, 40, "x", None, None))
    _mail(s.repo, "purchase", H, 9000005, 2, 200, now - 5 * DAY + 3_600_000, 1)
    _mail(s.repo, "sale", H, 9000005, 2, 2 * 150, now - 2 * DAY, 2)
    _mail(s.repo, "purchase", H, 9000003, 2, 200, now - 4 * DAY + 3_600_000, 3)
    _mail(s.repo, "sale", H, 9000003, 2, 2 * 150, now - 2 * DAY, 4)
    s.repo.commit()
    sig, meta = cal.realised_signals(s.repo, now)
    assert meta["resolved"] == 2 and meta["without_conf"] == 1 and len(sig) == 1
    assert sig[0]["conf"] == 0.8 and sig[0]["win"] and sig[0]["ret"] == pytest.approx(sig[0]["realised"] / 200)
    out = cal.summary(s, H, now, 7)
    high = out["realised"]["buckets"][0]
    assert high["bucket"] == "High" and high["n"] == 1 and high["delivered"] is not None
    assert out["realised"]["buckets"][2]["n"] == 0                  # the unknown one is NOT counted as Low
    assert out["realised"]["verdicts"]["High"]["code"] == "not_enough"
    assert out["calibration"]["eligible"] is False and out["calibration"]["enabled"] is False


# ── the opt-in adjustment ───────────────────────────────────────────────────────────────────────────────
def _rb(name, n, hit, conf):
    return {"bucket": name, "n": n, "hit_rate": hit, "mean_conf": conf}


def test_mapping_needs_min_realised_and_never_scales_up():
    assert cal.mapping([_rb("High", 19, 0.5, 0.8)])["eligible"] is False
    m = cal.mapping([_rb("High", 25, 0.6, 0.8), _rb("Medium", 25, 0.7, 0.5), _rb("Low", 5, 0.2, 0.2)])
    f = m["factors"]
    # isotonic: Medium's better hit rate is pooled with High's (0.65), so High -> 0.65/0.8, Medium capped at 1
    assert f["High"]["factor"] == pytest.approx(0.812, abs=1e-3) and f["Medium"]["factor"] == 1.0 and "Low" not in f
    assert "Low left as shown" in m["reason"]


def test_apply_rows_marks_every_adjusted_row_and_is_idempotent():
    m = cal.mapping([_rb("High", 30, 0.56, 0.8)])
    rows = [{"conf_effective": 0.8}, {"conf_effective": 0.5}, {"conf_effective": None}]
    assert cal.apply_rows(rows, m) == 1
    assert rows[0]["conf_effective"] == 0.56 and rows[0]["conf_uncalibrated"] == 0.8
    assert rows[0]["calibration"]["applied"] and "realised trades" in rows[0]["calibration"]["note"]
    assert "calibration" not in rows[1] and rows[2]["conf_effective"] is None
    cal.apply_rows(rows, m)
    assert rows[0]["conf_effective"] == 0.56                        # not scaled twice


def test_apply_board_is_off_by_default_and_never_uses_the_replay(app, monkeypatch):
    s = app.services()
    board = {"rows": [{"conf_effective": 0.9}]}
    assert cal.apply_board(s.repo, board, s.clock()) == {"rows": [{"conf_effective": 0.9}]}
    s.repo.set_setting(cal.SETTING, True)
    monkeypatch.setattr(sc, "replay_cached", lambda *a: pytest.fail("the adjustment must not read the replay"))
    b = cal.apply_board(s.repo, {"rows": [{"conf_effective": 0.9}]}, s.clock())
    assert b["rows"][0]["conf_effective"] == 0.9 and b["calibration"]["applied"] is False


def test_api_route(app):
    out = app.dispatch("GET", "/api/confidence-calibration", {"market": H, "days": "99"}, b"")
    assert out["horizon_days"] == 30 and out["replay"]["label"] == cal.REPLAY_LABEL
    assert out["thresholds"] == {"High": 0.7, "Medium": 0.4}


def test_replay_scores_repo_blizzard_rows_as_blizzard_data():
    """Days filled from the data repo ('repo:blizzard_api') are Blizzard data and must not fall to the
    unknown-source reliability (0.3), which made every replayed price Low (calibration finding, 0.25.0)."""
    from goldintel.flipping.scorecard import replay_confidence
    own = replay_confidence((4, "blizzard_api"), False, 14, 0.1, {}, 100)
    repo = replay_confidence((4, "repo:blizzard_api"), False, 14, 0.1, {}, 100)
    unknown = replay_confidence((4, "someone_else"), False, 14, 0.1, {}, 100)
    assert repo == own
    assert unknown < own


def test_freshen_runs_the_opt_in_calibration_hook(monkeypatch):
    """freshen() is where every surface gets conf_effective, so the opt-in calibration hangs there: it is called
    with the board, and with the setting off it changes nothing."""
    from goldintel.services import calibration, opportunities
    seen = []
    monkeypatch.setattr(calibration, "apply_board", lambda repo, board, now: seen.append(board) or board)

    class Repo:
        def get_setting(self, k, d=None):
            return d
    monkeypatch.setattr(opportunities, "_newest_scans", lambda repo, houses: {})
    b = opportunities.freshen(Repo(), {"market_id": "m", "built_at": 1, "rows": [{"conf": 0.8}]}, 2)
    assert seen == [b]
    assert b["rows"][0]["conf_effective"] == 0.8
