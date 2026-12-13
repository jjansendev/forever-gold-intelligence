"""Margin alerts (alerts_margin.py): a cross-house flip or a craft clearing a floor fires only on fresh prices; old
or unknown-age prices say "stale", a missing flip or an incomplete craft says "missing" (never zero)."""
from __future__ import annotations

import pytest

from goldintel import alerts_margin as am
from goldintel.db.repository import SQLiteRepository

M = "forever.us.normal.horde"
NOW = 1_795_600_000_000


class Svc:
    def __init__(self, repo, cross=None, craft=None):
        self.repo, self._cross, self._craft = repo, cross or [], craft or []
        self.calls = {"cross": 0, "craft": 0}

    def cross_ah(self, m):
        self.calls["cross"] += 1
        return {"opportunities": self._cross}

    def crafting(self, m):
        self.calls["craft"] += 1
        return {"all": self._craft}


@pytest.fixture()
def repo():
    from goldintel.markets import canonical_market as cm
    r = SQLiteRepository()
    r.upsert_market(cm("us", "normal", "horde"))
    r.commit()
    return r


def flip(key="2589", net=5000, buy_age_s=600, sell_age_s=900):
    return {"item_key": key, "buy_market": M, "profit_per_unit": net,
            "buy_observed_at": NOW - buy_age_s * 1000, "sell_observed_at": NOW - sell_age_s * 1000}


def test_add_validates(repo):
    for kw, msg in ((dict(kind="x"), "kind"), (dict(market_id="nope"), "market"), (dict(target="abc"), "item id"),
                    (dict(floor=0), "floor"), (dict(floor=True), "floor"), (dict(max_age_s=10), "max age")):
        args = dict(kind="cross", market_id=M, target="2589", floor=100, max_age_s=None, now=NOW) | kw
        with pytest.raises(am.BadAlert, match=msg):
            am.add(repo, **args)
    with pytest.raises(am.BadAlert, match="recipe id"):
        am.add(repo, kind="craft", market_id=M, target="Linen", floor=1, max_age_s=None, now=NOW)
    aid = am.add(repo, kind="cross", market_id=M, target="2589", floor=1000, max_age_s=None, now=NOW)
    assert repo.one("SELECT max_age_s FROM margin_alert WHERE alert_id=?", (aid,))["max_age_s"] == am.DEFAULT_MAX_AGE_S


def test_cross_fires_on_fresh_prices_and_states_why_otherwise(repo):
    a = am.add(repo, kind="cross", market_id=M, target="2589", floor=4000, max_age_s=3600, now=NOW)
    svc = Svc(repo, cross=[flip(net=5000), flip(net=3000)])
    fired = am.evaluate(svc, NOW)
    assert [f["alert_id"] for f in fired] == [a] and fired[0]["value"] == 5000 and fired[0]["age_s"] == 900
    row = repo.one("SELECT * FROM margin_alert WHERE alert_id=?", (a,))
    assert (row["last_state"], row["last_value"], row["last_triggered_at"]) == ("fired", 5000, NOW)
    # the oldest of the two houses' prices is what counts: one leg 2 h old -> stale, never fired
    svc = Svc(repo, cross=[flip(net=9000, sell_age_s=7200)])
    assert am.evaluate(svc, NOW + 1) == []
    row = repo.one("SELECT * FROM margin_alert WHERE alert_id=?", (a,))
    assert row["last_state"] == "stale" and row["last_age_s"] == 7200 and row["last_triggered_at"] == NOW
    # an unknown observation time is stale too
    assert am.evaluate(Svc(repo, cross=[flip() | {"sell_observed_at": None}]), NOW) == []
    assert repo.one("SELECT last_state FROM margin_alert")["last_state"] == "stale"
    # under the floor
    am.evaluate(Svc(repo, cross=[flip(net=100)]), NOW)
    assert repo.one("SELECT last_state FROM margin_alert")["last_state"] == "under"
    # no flip of it now: missing, no value (never 0)
    am.evaluate(Svc(repo, cross=[flip(key="4306")]), NOW)
    row = repo.one("SELECT * FROM margin_alert")
    assert row["last_state"] == "missing" and row["last_value"] is None


def test_craft_needs_a_complete_and_fresh_profit(repo):
    a = am.add(repo, kind="craft", market_id=M, target="3275", floor=2000, max_age_s=3600, now=NOW)
    ok = {"recipe_id": 3275, "complete": True, "profit": 2500, "age": 1200}
    assert [f["alert_id"] for f in am.evaluate(Svc(repo, craft=[ok]), NOW)] == [a]
    assert am.evaluate(Svc(repo, craft=[ok | {"age": 5000}]), NOW) == []
    assert repo.one("SELECT last_state FROM margin_alert")["last_state"] == "stale"
    assert am.evaluate(Svc(repo, craft=[ok | {"complete": False, "incomplete_reason": "no price for Linen"}]), NOW) == []
    row = repo.one("SELECT last_state, last_value FROM margin_alert")
    assert row["last_state"] == "missing" and row["last_value"] is None
    assert am.evaluate(Svc(repo, craft=[]), NOW) == []


def test_one_read_per_house_and_read_only_mode(repo):
    for t in ("2589", "4306", "2770"):
        am.add(repo, kind="cross", market_id=M, target=t, floor=1, max_age_s=3600, now=NOW)
    svc = Svc(repo, cross=[flip("2589"), flip("4306")])
    before = repo.conn.total_changes
    assert len(am.evaluate(svc, NOW, record=False)) == 2 and svc.calls["cross"] == 1
    assert repo.conn.total_changes == before


def test_the_worker_announces_with_freshness_and_no_promise(repo, monkeypatch):
    from goldintel import alerts
    am.add(repo, kind="cross", market_id=M, target="2589", floor=1000, max_age_s=3600, now=NOW)
    out: list = []
    for a in am.evaluate(Svc(repo, cross=[flip(net=5000)]), NOW, record=False):
        assert a["state"] == "fired"
        out.append(a)
    assert out
    src = open(alerts.__file__).read()
    assert "not a guaranteed profit" in src and "min old" in src
