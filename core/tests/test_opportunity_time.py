"""The opportunity layer's time objective (services/opportunities.py + goldintel/timing.py): rows whose minutes
are measured from the player's own records are ranked by gold per hour of their time, the others are listed with
their reason (and counted in `unranked_reasons`). SYNTHETIC rows (opportunity_fixture.py) and a synthetic model."""
from __future__ import annotations

import json

import opportunity_fixture as fx
from goldintel import timing
from goldintel.opportunity import score
from goldintel.services import opportunities as opp

G = 10_000
GEAR, ORE, HERB = 9100031, 9100032, 9100033


def _only(**kw):
    base = dict(flips=[], crosses=[], crafts=[], de=[], v2a=[], a2v=[], swings=[], shuffles=[])
    return fx.StubServices(**{**base, **kw})


def _model(travel=None):
    m = timing.TimeModel()
    for k, v in (("buy", 6.0), ("post", 10.0), ("mail", 2.0), ("travel", travel)):
        m.actions[k] = timing.Measure(v, 11 if v is not None else 0, "your timed actions (addon)",
                                      None if v is not None else timing.NO_RECORDS[k])
    return m


def _rows():
    gear = fx.flip(str(GEAR), "Gear Lot", units=10, unit=20 * G, resale=60 * G, profit=300 * G, days=2.0, conf=0.8)
    ore = fx.flip(str(ORE), "Ore Lot", units=50, unit=1 * G, resale=4 * G, profit=120 * G, days=1.5, conf=0.8)
    return gear, ore


def _market(**kw):
    gear, ore = _rows()
    return _only(flips=[gear, ore], crosses=[fx.cross(str(HERB), "Herb Run")], v2a=[fx.vendor_to_ah()], **kw)


def _patch(monkeypatch, travel=None):
    com = {GEAR: False, ORE: True, HERB: True}
    monkeypatch.setattr(opp, "time_inputs", lambda svc, rows: (_model(travel), com))


def _row(b, name):
    return next(r for r in b["rows"] if r["name"] == name)


def test_time_ranks_measured_rows_and_flips_the_order_against_gold_per_day(monkeypatch):
    _patch(monkeypatch)
    gpd = opp.build(_market(), fx.H, rank="score", objective="gold_per_day")
    t = opp.build(_market(), fx.H, rank="score", objective="time")
    # gold a day: the gear lot (300g in 2 days) leads the ore lot (120g in 1.5 days)
    assert [r["name"] for r in gpd["rows"]][:2] == ["Gear Lot", "Ore Lot"]
    # your time: the gear lot is 10 auctions bought and posted one by one (10 x 6 s + 10 x 10 s + 20 mails x 2 s =
    # 200 s); the ore is a commodity: one purchase, one post, two mails (20 s, under the 1 minute floor)
    gear, ore = _row(t, "Gear Lot"), _row(t, "Ore Lot")
    assert gear["opp"]["active_minutes"] == 3.33 and ore["opp"]["active_minutes"] == 0.33
    assert ore["score_parts"]["t"] == round(1 / 60, 3) and "1 minute floor" in ore["score_parts"]["t_basis"]
    assert [i.split(":")[1] for i in t["ranked"]] == [str(ORE), str(GEAR)]
    assert t["score_unit"] == "copper an hour of your time"
    assert gear["opp"]["gold_per_hour"] == round(gear["profit"] / (3.33 / 60))
    calc = gear["opp"]["calculation"]["time"]
    assert calc["samples"] == {"buy": 11, "post": 11, "mail": 11} and [s["count"] for s in calc["steps"]] == [10, 10, 20]
    assert gear["score_parts"]["t_detail"].startswith("10 buy x 6 s")
    assert ore["opp"]["rank_reason"].startswith("#1: ") and "an hour of your time" in ore["opp"]["rank_reason"]
    assert "g " in ore["opp"]["rank_reason"].split(":")[1], "the score in gold/silver/copper, not raw copper"


def test_rows_without_a_time_are_listed_with_their_reason_and_counted(monkeypatch):
    _patch(monkeypatch)                                   # no trip between houses measured
    t = opp.build(_market(), fx.H, rank="score", objective="time")
    cross, vendor = _row(t, "Herb Run"), _row(t, "Synthetic Thread")
    assert cross["score"] is None and "travel" in cross["score_parts"]["unranked"]
    assert cross["opp"]["unknown"]["gold_per_hour"].startswith("no time model for this row: travel")
    assert "vendor purchase" in vendor["opp"]["rank_reason"]
    reasons = {x["reason"]: x["n"] for x in t["unranked_reasons"]}
    assert sum(reasons.values()) == len(t["unranked"]) == 2
    best = opp.best_actions(_market(), fx.H, objective="time")
    assert [a["name"] for a in best["actions"]] == ["Ore Lot", "Gear Lot"]
    assert best["unranked_reasons"] == t["unranked_reasons"], "the UI needs no second call"
    # once a trip is measured the cross row is ranked too
    _patch(monkeypatch, travel=240.0)
    t2 = opp.build(_market(), fx.H, rank="score", objective="time")
    assert _row(t2, "Herb Run")["score"] is not None and len(t2["unranked"]) == 1


def test_no_records_means_nothing_is_ranked_by_time_never_a_default():
    t = opp.build(_market(), fx.H, rank="score", objective="time")      # the stub repository has no tables
    assert t["ranked"] == [] and t["unranked_reasons"]
    assert all(x["reason"].startswith("no time model") for x in t["unranked_reasons"])
    assert t["time_model"]["actions"]["buy"]["seconds"] is None


def test_ineligible_rows_carry_label_and_page_and_rows_carry_days_basis(monkeypatch):
    _patch(monkeypatch)
    b = opp.build(_market(), fx.H, rank="score", min_conf=0.75)          # the cross (0.5) and vendor (0.55) fail
    assert b["ineligible"]
    for x in b["ineligible"]:
        assert x["label"] == opp.LABELS[x["kind"]] and x["page"] == opp.PAGES[x["kind"]]
    basis = {r["name"]: r["days_basis"] for r in b["rows"]}
    assert basis["Herb Run"] == "horizon"                 # 10 units / (4 a day x 25%) = 10 days, capped at its 3
    assert basis["Synthetic Thread"] == "fixed_queue"
    assert basis["Gear Lot"] == "page"                                   # the Flipping page's own days
    plain = opp.build(_market(), fx.H)
    assert all("days_basis" not in r for r in plain["rows"]), "the default board is unchanged"


def test_board_days_are_the_expiry_model_numbers():
    """The board's own days (cross, vendor, craft, shuffle) now come from market/expiry.days_to_sell_detail with
    no cheaper stock: the same number as units / (rate x share)."""
    assert opp._days_to_sell(10, {"sizing_per_day": 4.0}) == 10 / (4.0 * opp.SHARE)
    assert opp._days_detail(10, 4.0, 0.25) == (10 / (4.0 * 0.25), "fixed_queue")
    assert opp._days_detail(0, 4.0, 0.25) == (None, None) and opp._days_detail(5, 0, 0.25) == (None, None)


def test_score_text_formats_money_objectives():
    assert score.score_text(1846.0, "gold_per_day") == "18s a day"
    assert score.score_text(1_234_567.0, "time") == "120g an hour of your time"
    assert score.score_text(99.4, "capital") == "99 gold a day per 1,000 gold tied up"
    assert score.score_text(None, "time") == "n/a"


def test_layer_output_is_json(monkeypatch):
    _patch(monkeypatch)
    json.dumps(opp.best_actions(_market(), fx.H, objective="time"))
