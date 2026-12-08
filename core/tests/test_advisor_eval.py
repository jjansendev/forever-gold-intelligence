"""E1: the advisor's scenario library, offline (router + tools + grounding, no model) on the synthetic evaluation
database. A scenario that starts failing is a regression: fix the advisor, or (if the expectation was wrong) the
scenario, and say why in docs/ADVISOR_EVAL.md."""
from __future__ import annotations

import pytest

from goldintel.advisor.eval.checks import untraceable
from goldintel.advisor.eval.runner import ScriptedProvider, report_markdown, run, score
from goldintel.advisor.eval.scenarios import SCENARIOS


@pytest.fixture(scope="module")
def result():
    return run()


def test_scenario_library_is_well_formed():
    ids = [s["id"] for s in SCENARIOS]
    assert len(ids) == len(set(ids)) >= 35
    cats = {s["category"] for s in SCENARIOS}
    assert {"character", "market", "crafting", "farming", "strategy", "followup", "routing", "grounding"} <= cats
    for s in SCENARIOS:
        assert {"id", "category", "scenario", "input", "expect"} <= set(s), s["id"]
        assert s["input"]["question"].strip(), s["id"]


def test_every_scenario_passes_offline(result):
    failed = [(r["id"], r["reasons"]) for r in result["results"] if not r["pass"]]
    assert not failed, report_markdown(result)


def test_metrics_are_reported(result):
    m = result["metrics"]
    assert m["scenarios"] == len(SCENARIOS)
    assert m["tool_selection_accuracy"] == 1.0 and m["hallucination_rate"] == 0.0
    assert m["numbers_checked"] > 50 and m["latency_ms"]["p50"] is not None
    assert m["tokens"] is None                                              # offline: no model, no tokens
    assert set(m["by_category"]) == {s["category"] for s in SCENARIOS}
    md = report_markdown(result)
    assert "| Scenario | Result |" in md and "Hallucination rate" in md


def test_scorer_catches_what_it_should():
    sc = {"id": "x", "expect": {"tools_all": ["get_item_market"], "tools_none": ["ledger_summary"],
                                "require": [["stale", "days old"]], "forbid": ["AH now"], "missing": "price",
                                "freshness": True, "args": {"capital_plan": {"bankroll": 5}}}}
    s = score(sc, "Price is 5g AH now.", [{"name": "ledger_summary", "input": {}}], [{"price": 10}], "q")
    text = " ".join(s["reasons"])
    for want in ("get_item_market not called", "ledger_summary should not", "missing phrase", "forbidden phrase",
                 "does not say what is missing", "no data age", "capital_plan not called", "untraceable"):
        assert want in text, want
    assert untraceable("ROI 24%, 3s 17c loss, 500 gold", [{"roi": 0.2418, "profit": -317}], "with 500 gold?")[1] == []
    assert untraceable("ROI 99%", [{"roi": 0.24}])[1] == ["ROI 99%"[4:]]


def test_scripted_provider_answers_without_tools():
    t = ScriptedProvider("hello").complete("sys", [], [])
    assert t.text == "hello" and t.tool_calls == []
