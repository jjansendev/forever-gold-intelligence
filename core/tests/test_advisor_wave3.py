"""The advisor's view of the 0.21 services: cooldown crafts, the catalogue scan, demand jumps, price gaps, structural
breaks, best actions and their explanation, realised farming, pipeline health, house mapping (read only), the gold
plan tool, demand caveats (relisting), and follow-ups on the working set of the previous answer."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from goldintel.advisor import router as R  # noqa: E402
from goldintel.advisor import workset as W  # noqa: E402
from goldintel.advisor.advisor import Advisor, build_tools  # noqa: E402
from goldintel.advisor.eval.fixture import build_eval_db  # noqa: E402
from goldintel.advisor.tools import SPECULATIVE, slim_demand  # noqa: E402
from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel.services import Services  # noqa: E402

NEW_ARGS = {"list_crafts": [{"kind": "cooldown"}, {"kind": "catalog", "limit": 2}, {"kind": "catalog", "offset": 5}],
            "get_market_signals": [{"kind": "demand_jumps"}, {"kind": "gaps"}, {"kind": "breaks"}],
            "get_opportunities": [{"risk": "balanced"}, {"id": "sample healing potion"}, {"id": "nothing like it"}],
            "list_farms": [{"session": 1}, {"session": 999}],
            "get_data_health": [{"kind": "pipeline"}, {"kind": "houses"}],
            "build_gold_plan": [{"target": 5_000_000, "capital": 1_000_000, "days": 7}]}


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    info = build_eval_db(str(tmp_path_factory.mktemp("adv3") / "e.db"))
    s = Services(SQLiteRepository(info["path"]), lambda: info["clock"])
    yield s, info["characters"]
    s.repo.close()


@pytest.fixture(scope="module")
def tools(env):
    s, chars = env
    return build_tools(s, None, chars["Testchar"], "balanced")


def test_new_modes_are_read_only_and_json(env, tools):
    s, _ = env
    before = s.repo.conn.total_changes
    for name, calls in NEW_ARGS.items():
        for a in calls:
            json.dumps(tools[name].fn(**a), default=str)
    assert s.repo.conn.total_changes == before


def test_cooldown_and_catalogue_scan(tools):
    cd = tools["list_crafts"].fn(kind="cooldown")
    assert cd["kind"] == "cooldown" and cd["rows"] == [] and "cooldown" in cd["missing"]
    cat = tools["list_crafts"].fn(kind="catalog", limit=5)
    row = cat["can_craft"]["rows"][0]
    assert row["name"] == "Sample Healing Potion" and row["profit"] > 0 and row["data_age"] and "evidence" in row
    assert row["demand"]["explain"].startswith("about") and row["demand"]["size_on_per_day"] is not None
    assert tools["list_crafts"].fn(kind="catalog", offset=5)["can_craft"]["rows"] == []      # paged
    assert "best" in tools["list_crafts"].fn()                                                  # default unchanged


def test_demand_jumps_gaps_and_breaks(tools):
    j = tools["get_market_signals"].fn(kind="demand_jumps")
    assert j["demand_jumps"] and all(r["evidence"] == SPECULATIVE for r in j["demand_jumps"])
    assert "relists" in j["demand_jumps_caveat"] and j["demand_jumps"][0]["demand"]["explain"]
    assert "shortage" not in j                                 # one kind asked, one kind returned
    g = tools["get_market_signals"].fn(kind="gaps")
    assert g["gaps"] == [] and "no price-gap layer" in g["gaps_missing"] and "SPECULATIVE" in g["gaps_label"]
    b = tools["get_market_signals"].fn(kind="breaks")
    assert b["breaks"] == [] and "structural break" in b["breaks_missing"] and "never offered" in b["breaks_basis"]


def test_slim_demand_prefers_the_adjusted_low_end_when_relisting_is_suspected():
    base = {"units_per_day": 20.0, "lo80": 12.0, "hi80": 30.0, "label": "good", "method": "lifecycle_v2",
            "sizing_per_day": 12.0}
    plain = slim_demand(dict(base))
    assert plain["size_on_per_day"] == 12.0 and "churn_suspect" not in plain
    churn = slim_demand({**base, "label": "rough", "label_before_caveats": "good", "churn_suspect": True,
                         "sales_adj": 6.0, "sales_adj_lo": 3.6, "sizing_per_day": 3.6,
                         "churn": {"suspect": True, "text": "relisting suspected: 20 estimated sales a day"},
                         "trust_why": ["relisting suspected"]})
    assert churn["churn_suspect"] is True and churn["size_on_per_day"] == 3.6 and churn["sales_adj_lo"] == 3.6
    assert "relisting suspected" in churn["explain"] and "churn_suspect" in churn["caveats"]
    assert slim_demand(None) is None
    text = R._demand_note({"demand": churn})
    assert "size on about 3.6 a day or fewer" in text


def test_a_churn_suspect_row_is_speculative(env, monkeypatch):
    s, chars = env
    from goldintel.market import demand as dm
    monkeypatch.setattr(dm, "estimate", lambda *a, **k: {
        "units_per_day": 20.0, "lo80": 12.0, "hi80": 30.0, "label": "rough", "method": "lifecycle_v2",
        "churn_suspect": True, "sales_adj": 6.0, "sales_adj_lo": 3.6, "label_before_caveats": "good"})
    t = build_tools(s, None, chars["Testchar"], "balanced")
    rows = t["list_crafts"].fn(kind="catalog")["can_craft"]["rows"]
    assert rows[0]["demand"]["size_on_per_day"] == 3.6 and rows[0]["evidence"] == SPECULATIVE


def test_best_actions_and_explain_one(tools):
    b = tools["get_opportunities"].fn(risk="cautious", limit=3)
    assert b["prefs"]["risk"] == "cautious" and b["actions"] and len(b["actions"]) <= 3
    a = b["actions"][0]
    assert a["rank_reason"] and a["stops"] and "ok" in a["eligibility"] and a["data_age"] and a["evidence"]
    assert "rows" not in b                                     # the board mode is untouched without a preference
    assert "rows" in tools["get_opportunities"].fn() and "actions" not in tools["get_opportunities"].fn()
    e = tools["get_opportunities"].fn(id="sample healing potion")
    assert e["name"] == "Sample Healing Potion" and {"ev", "p10", "risk_haircut", "score"} <= set(e["score_parts"])
    assert e["stops"]["max_buy"]["value"] and e["opportunity_cost"]
    miss = tools["get_opportunities"].fn(id="no such thing")
    assert miss["found"] is False and "no opportunity" in miss["missing"]


def test_realised_farming_is_kept_apart_from_the_estimate(tools):
    f = tools["list_farms"].fn()
    s1 = next(x for x in f["sessions"] if x["session_id"] == 1)
    assert s1["realised_gph_so_far"] == 2500 and s1["estimate_gph"] > s1["realised_gph_so_far"]
    one = tools["list_farms"].fn(session=1)
    assert one["realised_gph_so_far"] == 2500 and one["estimate_gph"] and "never add them up" in one["note"]
    assert tools["list_farms"].fn(session=999)["found"] is False


def test_pipeline_unknown_and_houses_read_only(env, tools, monkeypatch):
    p = tools["get_data_health"].fn(kind="pipeline")
    assert p["status"] == "unknown" and p["missing"] and "never healthy" in p["note"]
    h = tools["get_data_health"].fn(kind="houses")
    assert h["houses"] == [] and h["read_only"] is True and "cannot confirm or undo" in h["note"]
    from goldintel.sources import house_match

    def refuse(*a, **k):
        raise AssertionError("the advisor must never confirm or undo a mapping")
    monkeypatch.setattr(house_match, "confirm", refuse)
    monkeypatch.setattr(house_match, "undo", refuse)
    monkeypatch.setattr(house_match, "houses", lambda repo, now=None: [
        {"house": "us:113", "status": "eligible", "market": None, "candidate": "forever.us.pvp.horde",
         "text": "evidence complete for forever.us.pvp.horde (rule A)", "pairs": [{"x": 1}]}])
    s, chars = env
    a = Advisor(s)
    r = a.ask("Please confirm the house mapping for house-113", character_id=None)
    assert [c["name"] for c in r["tool_calls"]] == ["get_data_health"]
    assert "us:113: eligible" in r["answer"] and "never mine" in r["answer"]
    assert "pairs" not in json.dumps(tools["get_data_health"].fn(kind="houses"))


def test_gold_plan_tool_uses_the_characters_gold(env):
    s, chars = env
    t = build_tools(s, None, chars["Lowbie"], "balanced")
    p = t["build_gold_plan"].fn(target=1_000_000)
    assert p["start_gold"] == 25_000 and p["capital_basis"] == "Lowbie's gold"
    assert p["notes"] == ["no time frame given: 7 days assumed"] and p["evidence"] == SPECULATIVE
    for st in p["stages"]:
        for x in st["positions"]:
            assert x["data_age"] and "evidence" not in x


@pytest.mark.parametrize("q, want", [
    ("How do I get from 100g to 500g in a week?", {"capital": 1_000_000, "target": 5_000_000, "days": 7}),
    ("Plan to turn 500 gold into 2000 gold in 14 days", {"capital": 5_000_000, "target": 20_000_000, "days": 14}),
    ("I only play 30 minutes a day. How can I reach 500 gold?", {"target": 5_000_000, "max_minutes_per_day": 30}),
    ("I want 2k gold in two weeks without professions",
     {"target": 20_000_000, "days": 14, "no_professions": True}),
    ("reach 1000g safely", {"target": 10_000_000, "risk": "cautious"}),
    ("What should I do with 500 gold?", None),
    ("What if I only have 100 gold?", None),
])
def test_gold_plan_arguments(q, want):
    assert R.gold_plan_args(q) == want


@pytest.mark.parametrize("q, call", [
    ("Which cooldown crafts are profitable?", ("list_crafts", {"kind": "cooldown", "limit": 5})),
    ("Scan every recipe for profit", ("list_crafts", {"kind": "catalog", "limit": 5})),
    ("Which items have demand jumps?", ("get_market_signals", {"kind": "demand_jumps"})),
    ("Any price gaps?", ("get_market_signals", {"kind": "gaps"})),
    ("Did anything crash?", ("get_market_signals", {"kind": "breaks"})),
    ("What are the best actions right now?", ("get_opportunities", {"risk": "balanced", "limit": 5})),
    ("Why is Sample Vial ranked first?", ("get_opportunities", {"id": "sample vial"})),
    ("What did session 3 actually earn?", ("list_farms", {"session": 3})),
    ("Is the data repo syncing?", ("get_data_health", {"kind": "pipeline"})),
    ("Which Blizzard house is mapped to my market?", ("get_data_health", {"kind": "houses"})),
    ("Is the sales estimate just relisting?", ("get_strategy_knowledge", {"id": "relisting_churn"})),
])
def test_router_selects_the_new_modes(q, call):
    names = (("Sample Vial", None) if "Sample Vial" in q else (None, None))
    assert call in R.plan(q, has_character=True, names=names).calls


WS = {"tool": "get_opportunities", "args": {"risk": "balanced", "limit": 5},
      "rows": [{"kind": "craft", "id": "a", "name": "A", "cost": 900, "profit": 400, "profession": "Alchemy"},
               {"kind": "flip", "id": "b", "name": "B", "cost": 300, "profit": 50}]}


@pytest.mark.parametrize("q, fu, call", [
    ("Is this still profitable?", "recheck", ("get_opportunities", {"risk": "balanced", "limit": 10})),
    ("Is there a cheaper alternative?", "cheaper", ("get_opportunities", {"risk": "balanced", "limit": 10})),
    ("Show me the safer options", "safer", ("get_opportunities", {"risk": "balanced", "limit": 10})),
    ("Can I do this with my mage?", "eligible", ("get_opportunities", {"risk": "balanced", "limit": 10})),
    ("What if I only have 100 gold?", "budget", ("get_opportunities", {"risk": "balanced", "limit": 10})),
])
def test_followups_refetch_the_working_sets_tool(q, fu, call):
    p = R.plan(q, has_character=True, last=[{"kind": "opportunity"}], ws=WS)
    assert p.followup == fu and call in p.calls


def test_plan_followups_rebuild_the_plan_with_the_change():
    ws = {"tool": "build_gold_plan", "args": {"target": 20_000_000, "capital": 5_000_000, "days": 14},
          "rows": [{"id": "x"}]}
    p = R.plan("What if I only have 100 gold?", has_character=True, last=[{"kind": "craft"}], ws=ws)
    assert ("build_gold_plan", {"target": 20_000_000, "capital": 1_000_000, "days": 14}) in p.calls
    p = R.plan("And with only 30 minutes a day?", has_character=True, last=[{"kind": "craft"}], ws=ws)
    assert p.calls[0] == ("build_gold_plan", {"target": 20_000_000, "capital": 5_000_000, "days": 14,
                                              "max_minutes_per_day": 30})
    p = R.plan("Show me the safer options", has_character=True, last=[{"kind": "craft"}], ws=ws)
    assert p.calls[0][1]["risk"] == "cautious"


def test_workset_followup_lines_use_current_rows_only():
    now = [{"kind": "craft", "id": "a", "name": "A", "cost": 950, "profit": -10, "data_age": "data 1 h old",
            "profession": "Alchemy"},
           {"kind": "flip", "id": "c", "name": "C", "cost": 100, "profit": 30, "data_age": "data 1 h old"}]
    lines, shown = W.followup("recheck", WS, now)
    text = "\n".join(lines)
    assert "no longer profitable" in text and "B" in text and "No longer in the current list" in text
    assert "400" not in text and shown == [now[0]]           # the earlier figure is never repeated as current
    lines, shown = W.followup("cheaper", WS, now)
    assert shown == [now[1]] and "Cheaper than the cheapest" in lines[0]
    lines, shown = W.followup("budget", WS, now, bankroll=900)
    assert shown == [] and "0 fit" in lines[0] and "Over that budget: A" in "\n".join(lines)
    lines, _ = W.followup("eligible", WS, now, character={"name": "Lowbie", "gold": 25_000, "professions": []})
    assert "professions were never recorded" in "\n".join(lines)
    lines, _ = W.followup("eligible", WS, now, character={"name": "T", "gold": 500,
                                                           "professions": [{"name": "Alchemy"}]})
    assert "costs more than your gold" in lines[1] and "you have it" in lines[1]


def test_rows_of_every_listable_tool_and_build():
    assert W.rows_of("list_flips", {"opportunities": [{"item_key": "1", "name": "X", "acquisition_cost": 5,
                                                       "expected_net_profit": 2, "risk": "low"}]})[0]["cost"] == 5
    assert W.rows_of("get_opportunities", {"error": "boom"}) == []
    plan = {"stages": [{"positions": [{"id": "p", "name": "P", "kind": "flip", "cost": 9, "expected_profit": 3,
                                       "worse_profit": 1}]}]}
    assert W.rows_of("build_gold_plan", plan)[0] == {"kind": "flip", "id": "p", "name": "P", "cost": 9, "profit": 3,
                                                     "p10": 1}
    ws = W.build([("get_character", {}, {"name": "T"}), ("build_gold_plan", {"target": 1}, plan)], 5)
    assert ws == {"tool": "build_gold_plan", "args": {"target": 1}, "rows": W.rows_of("build_gold_plan", plan), "at": 5}


def test_the_working_set_is_stored_with_the_answer_and_drives_the_next_question(env):
    s, chars = env
    a = Advisor(s)
    r1 = a.ask("What are the best actions right now?", character_id=chars["Testchar"])
    conv = r1["conversation_id"]
    ws = a.last_working_set(conv)
    assert ws["tool"] == "get_opportunities" and ws["rows"] and ws["rows"][0]["id"].startswith("craft:")
    stored = json.loads(a.history(conv)[-1]["tool_json"])
    assert stored["working_set"] == ws
    r2 = a.ask("Is this still profitable?", conversation_id=conv, character_id=chars["Testchar"])
    assert r2["tool_calls"][0]["name"] == "get_opportunities" and "Re-checked" in r2["answer"]
    assert "Best actions now" not in r2["answer"]               # the follow-up answers about the same rows only
    r3 = a.ask("Why is that one first?", conversation_id=conv, character_id=chars["Testchar"])
    assert r3["tool_calls"][0]["input"] == {"id": ws["rows"][0]["id"]} and "Score" in r3["answer"]
