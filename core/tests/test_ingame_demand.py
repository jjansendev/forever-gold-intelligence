"""Demand signals in game (companion/ingame/demand.py): the dashboard's demand jumps per house, compact, own
estimates only. Synthetic rows; the service is a stand-in so the row mapping is tested on its own, then the real
data file is built once to show the section is written and stays inside its budget."""
from __future__ import annotations

from goldintel.companion import datafile, ingame
from goldintel.companion.ingame import Context
from goldintel.companion.ingame import demand

NOW = 1_795_000_000_000


class Svc:
    def __init__(self, items, fail=()):
        self.items, self.fail = items, set(fail)

    def signals_demand_jumps(self, market_id):
        if market_id in self.fail:
            raise RuntimeError("boom")
        return {"items": self.items, "caveat": "includes some cancellations", "estimate": True}


ITEM = {"item_key": "2589", "name": "Linen Cloth", "sold_per_day_recent": 42.44, "sold_per_day_before": 12.0,
        "ratio": 3.537, "recent_hours": 60.0, "price_state": "flat", "price_change": 0.012, "conf": 0.61,
        "age": 1800, "basis": "live", "flags": [],
        # third-party figures ride along on the dashboard's rows: they must never reach the game file
        "external_sold_per_day": 50.0, "external_source": "umbral"}


def ctx(svc, houses=None):
    return Context(svc=svc, now=NOW, houses={"horde": "m-h", "alliance": "m-a"} if houses is None else houses, data={})


def test_rows_are_compact_own_estimates_with_trust():
    out = demand.build(ctx(Svc([ITEM, {"item_key": "1:2", "sold_per_day_recent": 1, "sold_per_day_before": 1},
                                {"item_key": "77", "sold_per_day_recent": None, "sold_per_day_before": 2}])))
    rows = out["houses"]["horde"]["rows"]
    assert rows == [{"id": 2589, "n": "Linen Cloth", "r": 42.4, "b": 12.0, "x": 3.54, "h": 60.0, "p": "f", "pc": 0.012,
                     **Context.trust(ITEM)}]
    assert out["why"] == "includes some cancellations"
    flat = repr(out)
    assert "50.0" not in flat and "umbral" not in flat and "external" not in flat


def test_the_cap_keeps_the_apps_order_and_says_the_total():
    items = [dict(ITEM, item_key=str(1000 + i)) for i in range(demand.LIMIT + 5)]
    h = demand.build(ctx(Svc(items)))["houses"]["horde"]
    assert len(h["rows"]) == demand.LIMIT and h["total"] == demand.LIMIT + 5 and h["rows"][0]["id"] == 1000


def test_one_house_failing_leaves_out_only_that_house_and_no_house_means_no_section():
    out = demand.build(ctx(Svc([ITEM], fail={"m-a"})))
    assert set(out["houses"]) == {"horde"}
    assert demand.build(ctx(Svc([ITEM]), houses={})) is None


def test_written_by_the_real_data_file_inside_its_budget():
    from test_cross_ah import build
    svc = build()
    d = datafile.build(svc)
    sec = d["ext"]["demand"]
    assert sec["v"] == demand.VERSION and set(sec["houses"]) <= set(d["markets"])
    assert "demand" in ingame.KNOWN and not sec.get("err") and not sec.get("warn")
