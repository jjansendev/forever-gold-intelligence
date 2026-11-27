"""Making the data-hungry features useful sooner, honestly: the whole published history window is
imported (and its depth recorded), dips give a labelled rough look from 3 days, and the Scorecard
scores each rule on the replay until it has enough live signals. SYNTHETIC data."""
import json
import math

from goldintel.db.repository import SQLiteRepository
from goldintel.flipping import scorecard
from goldintel.market.history import HistoryService, epoch_day
from goldintel.market.watch import DIP_MIN_DAYS, DIP_ROUGH_DAYS, dips
from goldintel.markets import canonical_market
from goldintel.services import Services
from goldintel.sources import hub

from test_hub import raw_server
from test_hub_history import D0, DAY, H, build_day

NOW = 1_795_000_000_000
TODAY = epoch_day(NOW)
HO = "forever.us.pvp.horde"


def _day(repo, key, day, value, units=20):
    repo.save_price_daily({"market_id": HO, "item_key": str(key), "day": day, "min_unit": value, "p10_unit": value,
                           "median_unit": value, "mean_unit": value, "max_unit": value, "market_value": value,
                           "units_listed": units, "listings": 6, "snapshots": 4, "outliers_removed": 0,
                           "sources": "blizzard_api", "confidence": 0.8, "computed_at": NOW})


def _repo():
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    return repo


def test_every_published_history_day_is_imported_and_its_depth_recorded(tmp_path):
    out = tmp_path / "data"
    build_day(out, hours=3 * 24 + 4)
    m = json.loads((out / "manifest.json").read_text())
    r = SQLiteRepository(str(tmp_path / "gi.db"))
    res = hub.import_history(r, m, hub.base_url("x/y"), "us", raw_server(out)[0], D0 + 4 * DAY)
    assert res["days"] == 3
    assert r.one("SELECT COUNT(DISTINCT day) n FROM price_daily")["n"] == 3
    assert r.one("SELECT COUNT(DISTINCT day) n FROM demand2_daily")["n"] >= 2
    pub = r.get_setting("hub.history_published")
    assert pub == {"days": 3, "first_day": D0 // DAY, "last_day": D0 // DAY + 2, "keeps_days": 30}


def test_dips_rough_from_three_days_labelled():
    repo = _repo()
    for d in (3, 2, 1):
        _day(repo, 9_400_020, TODAY - d, 1000 + d * 5, units=20)
    _day(repo, 9_400_020, TODAY, 600, units=60)
    repo.commit()
    out = dips(repo, HistoryService(repo), HO, NOW)
    assert out["rough"] and out["days_of_history"] == DIP_ROUGH_DAYS < DIP_MIN_DAYS
    assert [x["item_key"] for x in out["items"]] == ["9400020"] and out["items"][0]["days"] == 3
    assert out["basis"].startswith("ROUGH: only 3 day(s)")
    full = dips(repo, HistoryService(repo), HO, NOW, min_days=3)     # asking for 3 explicitly: not "rough"
    assert not full["rough"] and full["items"]


def test_dips_empty_state_says_how_many_days_and_when():
    repo = _repo()
    _day(repo, 1, TODAY - 1, 100)
    _day(repo, 1, TODAY, 100)
    repo.set_setting("hub.history_published", {"days": 2})
    repo.commit()
    out = dips(repo, HistoryService(repo), HO, NOW)
    assert out["items"] == [] and out["days_of_history"] == 1 and out["published_days"] == 2
    assert "needs 5+ days" in out["basis"] and "about 2 day(s)" in out["basis"]
    assert out["expected_at"] == (TODAY + 3) * 86_400_000 + 3 * H


def _row(value, n, net=0.1, code="too_few"):
    return {"dimension": "rule", "value": value, "n": n, "hit_rate": 0.5, "mean_net": net, "net_ci90": None,
            "mean_baseline": 0.0, "mean_excess": net, "excess_ci90": None, "verdict": code, "verdict_code": code,
            "demoted": False}


def test_primary_uses_the_replay_until_a_rule_has_enough_live_signals():
    live = [_row("flip_balanced", 3, net=0.5), _row("flip_rare", scorecard.MIN_SIGNALS, net=-0.2, code="loses")]
    rep = [_row("flip_balanced", 40, net=0.05, code="profitable"), _row("flip_rare", 30, net=0.3),
           _row("flip_commodity", 25, net=0.01, code="unclear"), {**_row("x", 9), "dimension": "risk"}]
    p = {r["rule"]: r for r in scorecard.primary(live, rep)}
    assert set(p) == {"flip_balanced", "flip_rare", "flip_commodity"}
    b = p["flip_balanced"]
    assert (b["source"], b["source_label"], b["n"], b["mean_net"]) == ("replay", "replayed on past prices", 40, 0.05)
    assert b["live"]["n"] == 3 and b["replay"]["n"] == 40 and b["live_needed"] == scorecard.MIN_SIGNALS - 3
    assert (p["flip_rare"]["source"], p["flip_rare"]["n"], p["flip_rare"]["verdict_code"]) == \
        ("live", scorecard.MIN_SIGNALS, "loses")
    assert p["flip_commodity"]["live"] is None and p["flip_commodity"]["live_signals"] == 0


def test_evaluate_reports_primary_and_history_depth(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "t.db"))
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    today = NOW // DAY
    for i in range(30):                         # 30 items over 25 days, wobbling around 10s
        for d in range(today - 25, today + 1):
            _day(repo, 3000 + i, d, round(1000 * (1 + 0.3 * math.sin(d + i))), units=50)
    repo.commit()
    r = scorecard.evaluate(Services(repo, lambda: today * DAY + H), HO, 3)
    assert r["history"]["days"] == 26 and r["history"]["replay_in_days"] == 0
    assert r["history"]["rule_needs_days"]["flip_conservative"]["days"] == 14 + 3 + 1
    assert r["primary"] and all(x["source"] == "replay" and x["replay"]["n"] == x["n"] for x in r["primary"])
    empty = _repo()
    e = scorecard.evaluate(Services(empty, lambda: NOW), HO, 7, with_replay=False)
    assert e["primary"] == [] and e["history"]["days"] == 0 and e["history"]["replay_in_days"] == 3 + 7 + 1
