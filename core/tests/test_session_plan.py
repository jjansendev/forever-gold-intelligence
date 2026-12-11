"""Session planner (services/session_plan.py). Pure selection and order on fixed candidates, then the whole plan on
the SYNTHETIC realm of tests/alts_fixture.py."""
import pytest

import alts_fixture as F
from goldintel.services.session_plan import PHASES, plan_from, session_plan

HOME, NEU = F.HORDE, F.NEUTRAL


def cand(cid, *, p50, minutes, capital=0, buy=HOME, sell=HOME, p10=None, uses=(), proceeds=None, gpd=None):
    steps = [{"phase": "ah", "where": buy, "text": f"buy {cid}", "one_press_each": True},
             {"phase": "mailbox", "where": "mailbox", "text": f"mail {cid}"},
             {"phase": "post", "where": sell, "text": f"post {cid}", "one_press_each": True}]
    return {"id": cid, "source": "test", "kind": "flip", "name": cid, "houses": sorted({buy, sell}), "uses": list(uses),
            "steps": steps, "p50": p50, "p10": p50 // 2 if p10 is None and p50 is not None else p10,
            "capital": capital, "minutes": minutes, "minutes_reason": None if minutes is not None else "not measured",
            "proceeds": proceeds, "gold_per_day": gpd, "conf": 0.6}


def test_respects_the_time_and_gold_budgets_and_says_why():
    cs = [cand("a", p50=5000, minutes=10, capital=20_000), cand("b", p50=4000, minutes=4, capital=1000),
          cand("c", p50=3000, minutes=1, capital=60_000), cand("d", p50=900, minutes=9, capital=100),
          cand("e", p50=800, minutes=None)]
    p = plan_from(cs, minutes=15, gold=50_000, home=HOME)
    t = p["totals"]
    assert t["minutes"] <= 15 and t["capital"] <= 50_000
    assert {a["id"] for a in p["actions"]} == {"a", "b"}
    why = {x["id"]: x["code"] for x in p["left_out"]}
    assert why == {"c": "gold", "d": "time", "e": "untimed"}
    assert t["expected_profit"] == {**t["expected_profit"], "p50": 9000, "p10": 4500}
    assert t["minutes_left"] == 1 and t["gold_left"] == 29_000
    # allow_untimed: listed after, and the total time says it is incomplete
    p = plan_from(cs, minutes=15, gold=50_000, home=HOME, allow_untimed=True)
    assert "e" in {a["id"] for a in p["actions"]} and p["totals"]["time_complete"] is False


def test_no_gold_known_applies_no_gold_budget_and_bad_inputs_raise():
    p = plan_from([cand("a", p50=10, minutes=1, capital=10**9)], minutes=5, gold=None)
    assert [a["id"] for a in p["actions"]] == ["a"] and p["totals"]["gold_left"] is None
    for bad in ({"minutes": 0, "gold": 1}, {"minutes": 5, "gold": -1}, {"minutes": 5, "gold": 1.5}):
        with pytest.raises(ValueError):
            plan_from([], **bad)


def test_same_stock_is_used_once_and_idle_stock_comes_after_profit():
    cs = [cand("x", p50=500, minutes=2, uses=[(1, 7)]), cand("y", p50=400, minutes=2, uses=[(1, 7)]),
          cand("idle", p50=None, minutes=1, proceeds=9000, gpd=300)]
    p = plan_from(cs, minutes=30, gold=0, home=HOME)
    assert [a["id"] for a in p["actions"]] == ["x", "idle"]
    assert {x["id"]: x["code"] for x in p["left_out"]} == {"y": "overlap"}
    assert p["totals"]["proceeds_from_held_stock"] == 9000 and p["totals"]["expected_profit"]["p50"] == 500


def test_orders_by_location_ah_mailbox_craft_post_and_labels_estimates():
    cs = [cand("n1", p50=900, minutes=3, buy=NEU, sell=HOME), cand("h1", p50=800, minutes=3, buy=HOME, sell=NEU),
          cand("h2", p50=700, minutes=3, buy=HOME, sell=HOME)]
    cs[2]["steps"].insert(2, {"phase": "craft", "where": "craft", "text": "craft h2"})
    p = plan_from(cs, minutes=60, gold=None, home=HOME)
    work = [s for s in p["steps"] if s["phase"] != "travel"]
    order = [PHASES.index(s["phase"]) for s in work]
    assert order == sorted(order)                                   # AH, mailbox, craft, post
    ah = [s["where"] for s in work if s["phase"] == "ah"]
    assert ah == [HOME, HOME, NEU]                                  # your house first, each house once
    post = [s["where"] for s in work if s["phase"] == "post"]
    assert post == [NEU, HOME, HOME]                                # posting starts where buying ended
    trips = [s["where"] for s in p["steps"] if s["phase"] == "travel"]
    assert trips == [HOME, NEU, HOME]
    for s in work:
        assert s["estimate"] is True and s["minutes_basis"]
    assert all(s["one_press_each"] for s in work if s["phase"] in ("ah", "post"))
    assert set(p["totals"]["basis"]) >= {"minutes", "p50", "p10", "capital"}


def test_whole_plan_on_the_synthetic_realm():
    svc = F.build()
    F.add_times(svc)
    p = session_plan(svc, minutes=30, gold=100_000, market_id=HOME, min_conf=0.3)
    assert p["build_id"] and p["sources"]["best_actions"]["eligible"] >= 1 and not p["errors"]
    assert p["totals"]["minutes"] <= 30 and p["totals"]["capital"] <= 100_000
    kinds = {a["source"] for a in p["actions"]}
    assert kinds == {"best_actions", "alts"}
    # mailing materials is never timed by the addon: listed as left out, with the reason
    left = {x["id"]: x for x in p["left_out"]}
    m = next(x for i, x in left.items() if i.startswith("mats_to_alt:"))
    assert m["code"] == "untimed" and "not measured" in m["reason"]
    assert p["totals"]["minutes_route"] is not None and p["totals"]["minutes_route"] <= p["totals"]["minutes"]
    assert any("hardware press" in n for n in p["notes"])
    # a tight budget: fewer actions, each one left out says why
    q = session_plan(svc, minutes=1, gold=100_000, market_id=HOME, min_conf=0.3)
    assert q["totals"]["minutes"] <= 1 and any(x["code"] == "time" for x in q["left_out"])
    # only the Ally online: actions at houses no online character reaches are left out
    r = session_plan(svc, minutes=30, gold=100_000, market_id=HOME, min_conf=0.3, characters=[svc._ids["ally"]])
    assert all(x["source"] != "best_actions" for x in r["actions"])
    assert any(x["code"] == "characters" for x in r["left_out"])
