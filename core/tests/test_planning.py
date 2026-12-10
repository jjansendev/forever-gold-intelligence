"""The deterministic gold plan (goldintel/planning.py): staged positions sized by quarter-Kelly, expected and
worse-case gold at each checkpoint, the rule to move on, and the chance of falling short, on synthetic boards."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from goldintel import planning as P

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

G = 10_000          # copper per gold


def act(rid: str, *, cost: int, profit: int, p10: int, days: float, qty: int = 100, score: float = 100,
        kind: str = "flip", profession: str | None = None, active: float | None = None) -> dict:
    """A best_actions row as services/opportunities.best_actions returns it (the fields the planner reads)."""
    return {"id": rid, "kind": kind, "name": rid.title(), "plan": f"buy {qty} {rid}", "cost": cost, "profit": profit,
            "p10": p10, "days": days, "conf": 0.7, "qty": qty, "score": score, "profession": profession,
            "stops": {"max_buy": {"value": cost // qty + 1}, "min_sell": {"value": cost // qty},
                      "expires": {"value": 1_800_000_000_000}},
            "opp": {"active_minutes": active, "observed_at": 1_799_000_000_000, "age_s": 600,
                    "items": [{"role": "sell", "item_key": "9000001"}]}}


BOARD = [act("herb", cost=100 * G, profit=50 * G, p10=30 * G, days=1, score=300),
         act("ore", cost=60 * G, profit=12 * G, p10=-3 * G, days=2, score=100)]


def test_target_reachable_stages_checkpoints_and_rules():
    p = P.plan_from_actions(BOARD, start_copper=1000 * G, target_copper=1200 * G, horizon_days=7)
    assert p["reachable"] is True and p["evidence"] == "speculative"
    assert len(p["stages"]) == 3 and [s["to_day"] for s in p["stages"]] == [2.3, 4.7, 7.0]
    s1 = p["stages"][0]
    assert s1["start_gold"] == 1000 * G and s1["positions"][0]["id"] == "herb"
    assert s1["positions"][0]["units"] == 100 and s1["positions"][0]["limited_by"]     # sized by capital.size
    assert s1["positions"][0]["stops"]["max_buy"] == 1 * G + 1
    gold = [s["checkpoint"]["expected_gold"] for s in p["stages"]]
    worse = [s["checkpoint"]["worse_gold"] for s in p["stages"]]
    assert gold == sorted(gold) and all(w <= e for w, e in zip(worse, gold))
    assert p["expected_gold"] == gold[-1] >= 1200 * G and p["worse_gold"] == worse[-1]
    assert "stop and re-plan" in s1["move_on"] and "max_buy" in s1["move_on"] and "rescan" in s1["move_on"]
    assert 0.01 <= p["shortfall_chance"] < 0.5
    assert "never a guarantee" in p["statement"] and "at or above the target" in p["statement"]
    lo, hi = p["range_gold"]
    assert lo <= p["expected_gold"] <= hi
    assert any("repeats" in a for a in p["assumptions"])


def test_target_unreachable_says_so_with_the_realistic_range():
    p = P.plan_from_actions(BOARD, start_copper=1000 * G, target_copper=100_000 * G, horizon_days=7)
    assert p["reachable"] is False and p["shortfall_chance"] == 0.99
    assert "not reachable in 7 day(s)" in p["statement"] and "Realistic range" in p["statement"]
    assert p["expected_gold"] < 100_000 * G
    near = P.plan_from_actions(BOARD, start_copper=1000 * G, target_copper=1500 * G, horizon_days=7)
    assert near["reachable"] is False and near["more_days_needed"] >= 1
    assert f"about {near['more_days_needed']} more day(s)" in near["statement"]


def test_low_capital_100g_sizes_down_and_leaves_out_what_does_not_fit():
    board = BOARD + [act("sword", cost=400 * G, profit=200 * G, p10=50 * G, days=1, qty=1, score=500)]
    p = P.plan_from_actions(board, start_copper=100 * G, target_copper=500 * G, horizon_days=7)
    pos = p["stages"][0]["positions"]
    assert "sword" not in [x["id"] for x in pos]                 # one unit costs more than the caps allow
    herb = next(x for x in pos if x["id"] == "herb")
    assert herb["units"] == 10 and herb["cost"] == 10 * G         # 10% of 100g per item (capital.MAX_ITEM_PCT)
    assert herb["limited_by"] == "per-item cap"
    assert p["stages"][0]["invested_gold"] <= 100 * G and p["reachable"] is False


def test_no_eligible_rows_gives_no_plan_and_the_reason():
    p = P.plan_from_actions([], start_copper=100 * G, target_copper=500 * G, horizon_days=7,
                            empty_reason="every profitable row fails a gate (see ineligible)")
    assert p["stages"] == [] and p["reachable"] is False and p["expected_gold"] == 100 * G
    assert "no plan can be built: every profitable row fails a gate" in p["missing"]
    p2 = P.plan_from_actions([act("x", cost=10 * G, profit=-1, p10=-5, days=1)], start_copper=100 * G,
                             target_copper=500 * G)
    assert p2["left_out"] == {"no expected profit": 1} and "no expected profit (1)" in p2["missing"]


def test_time_constraint_unknown_without_active_minutes_and_applied_with_them():
    p = P.plan_from_actions(BOARD, start_copper=1000 * G, target_copper=1100 * G, horizon_days=7,
                            constraints={"max_minutes_per_day": 30})
    assert p["time_constraint"] == P.NO_TIME and p["stages"][0]["positions"]
    timed = [act("herb", cost=100 * G, profit=50 * G, p10=30 * G, days=1, score=300, active=40),
             act("ore", cost=60 * G, profit=12 * G, p10=-3 * G, days=2, score=100, active=10)]
    p2 = P.plan_from_actions(timed, start_copper=1000 * G, target_copper=1100 * G, horizon_days=7,
                             constraints={"max_minutes_per_day": 30})
    assert "time_constraint" not in p2
    assert [x["id"] for x in p2["stages"][0]["positions"]] == ["ore"]     # herb needs 40 min a day: over 30
    mixed = [timed[0], BOARD[1]]
    p3 = P.plan_from_actions(mixed, start_copper=1000 * G, target_copper=1100 * G, horizon_days=7,
                             constraints={"max_minutes_per_day": 30})
    assert "only to the 1 row(s) with measured active minutes" in p3["time_constraint"]


def test_no_professions_leaves_out_crafts_and_says_so():
    board = [act("potion", cost=50 * G, profit=30 * G, p10=10 * G, days=1, kind="craft", profession="Alchemy",
                 score=900)] + BOARD
    p = P.plan_from_actions(board, start_copper=1000 * G, target_copper=1100 * G, horizon_days=7,
                            constraints={"no_professions": True})
    assert p["left_out"] == {"needs a profession": 1}
    assert "potion" not in [x["id"] for s in p["stages"] for x in s["positions"]]


def test_capital_unknown_target_met_bad_input_and_determinism():
    assert "your gold is not known" in P.plan_from_actions(BOARD, start_copper=None, target_copper=G)["missing"]
    met = P.plan_from_actions(BOARD, start_copper=600 * G, target_copper=500 * G)
    assert met["stages"] == [] and met["reachable"] is True and "already have" in met["statement"]
    dflt = P.plan_from_actions(BOARD, start_copper=1000 * G, target_copper=1100 * G)
    assert dflt["horizon_days"] == 7 and dflt["notes"] == ["no time frame given: 7 days assumed"]
    with pytest.raises(ValueError):
        P.constraints_of({"risk": "yolo"})
    with pytest.raises(ValueError):
        P.constraints_of({"max_minutes_per_day": 0})
    a = P.plan_from_actions(BOARD, start_copper=1000 * G, target_copper=1300 * G, horizon_days=5)
    b = P.plan_from_actions([dict(x) for x in reversed(BOARD)], start_copper=1000 * G, target_copper=1300 * G,
                            horizon_days=5)
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def test_build_gold_plan_reads_best_actions_and_writes_nothing(tmp_path):
    from goldintel.advisor.eval.fixture import build_eval_db
    from goldintel.db.repository import SQLiteRepository
    from goldintel.services import Services
    info = build_eval_db(str(tmp_path / "e.db"))
    s = Services(SQLiteRepository(info["path"]), lambda: info["clock"])
    try:
        before = s.repo.conn.total_changes
        p = P.build_gold_plan(s, info["market"], 500 * G, 7, {"capital": 100 * G})
        assert s.repo.conn.total_changes == before
        assert p["start_gold"] == 100 * G and p["capital_basis"] == "the gold you entered"
        assert p["rows_considered"] >= 1 and p["stages"] and p["reachable"] is False
        none = P.build_gold_plan(s, info["market"], 500 * G, 7, {"capital": 100 * G, "no_professions": True})
        assert none["stages"] == [] or all(x["kind"] not in P.NO_PROFESSION_KINDS
                                           for st in none["stages"] for x in st["positions"])
        with pytest.raises(ValueError):
            P.build_gold_plan(s, info["market"], 0, 7)
    finally:
        s.repo.close()
