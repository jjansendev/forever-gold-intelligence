"""Every advisor tool function runs against data (11_TEST_COVERAGE §7.5): an LLM-requested tool call must
return a JSON-serialisable result of the documented shape, accept exactly the parameters its schema
announces, and fail cleanly without data."""
from __future__ import annotations

import inspect
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from make_sample_db import build  # noqa: E402

from goldintel.advisor.advisor import build_tools  # noqa: E402
from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel.services import Services  # noqa: E402

EXPECTED = {
    "get_item_market": {"item_key", "name", "market_value", "observed_at", "confidence", "buy_quote", "sell_quote"},
    "list_flips": {"strategy", "opportunities", "evaluated", "fees"},
    "list_cross_ah_flips": {"houses", "opportunities", "evaluated", "skipped_reasons", "cut_rate"},
    "list_gold_guides": {"guides", "note"},
    "list_crafts": {"best", "unprofitable_count", "incomplete_count", "undervalued_materials", "recipes_considered"},
    "list_farms": {"top", "note", "sessions_recorded", "basis"},
    "get_character": {"character_id", "name", "level", "faction", "gold", "professions"},
    "ledger_summary": {"range", "balances", "farming_gph_observed_raw"},
}


@pytest.fixture(scope="module")
def svc(tmp_path_factory):
    s = Services(SQLiteRepository(build(str(tmp_path_factory.mktemp("adv") / "s.db"))))
    yield s
    s.repo.close()


@pytest.fixture(scope="module")
def tools(svc):
    char = svc.repo.characters()[0]["character_id"]
    return build_tools(svc, None, char, "balanced")


def test_every_tool_is_covered_and_its_schema_matches_its_function(tools):
    assert set(tools) == set(EXPECTED) | {"capital_plan"}
    for t in tools.values():
        sig = inspect.signature(t.fn)
        assert set(t.params) == set(sig.parameters), t.name           # the model can pass every param, no more
        required = {n for n, p in sig.parameters.items() if p.default is inspect.Parameter.empty}
        assert required <= set(t.params), t.name


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_tool_returns_its_documented_shape(tools, name):
    out = tools[name].fn() if name != "get_item_market" else tools[name].fn(item="Sample")
    json.dumps(out, default=str)                                     # what the advisor sends to the model
    assert EXPECTED[name] <= set(out), (name, sorted(out))


def test_tool_parameters_work(tools, svc):
    flips = tools["list_flips"].fn(strategy="conservative", limit=2)
    assert flips["strategy"] and len(flips["opportunities"]) <= 2
    assert len(tools["list_crafts"].fn(limit=1)["best"]) <= 1
    assert tools["get_item_market"].fn(item="no such item zzz") == {"found": False, "query": "no such item zzz"}
    key = svc.search_items(svc.default_market(), "Sample", limit=1)[0]["item_key"]
    assert tools["get_item_market"].fn(item=key)["item_key"] == key   # by item key, not search
    plan = tools["capital_plan"].fn(bankroll=5_000_000, reserve=1_000_000)
    json.dumps(plan, default=str)
    assert tools["ledger_summary"].fn(days=30)["range"]


def test_without_a_character_the_tool_lists_them(svc):
    out = build_tools(svc, None, None, "balanced")["get_character"].fn()
    assert out["selected"] is False and out["characters"]


def test_without_market_data_tools_fail_with_a_clear_error(tmp_path):
    s = Services(SQLiteRepository(str(tmp_path / "empty.db")))
    try:
        t = build_tools(s, None, None, "balanced")
        for name in ("get_item_market", "list_flips", "list_crafts", "list_cross_ah_flips", "list_farms"):
            with pytest.raises(ValueError, match="no market data"):
                t[name].fn(**({"item": "x"} if name == "get_item_market" else {}))
    finally:
        s.repo.close()


def test_bad_tool_calls_from_a_model_come_back_as_data_not_a_crash(svc, tools):
    from goldintel.advisor.advisor import Advisor
    adv = Advisor(svc, None)
    results, calls = [], []
    assert adv._call(tools, "drop_tables", {}, results, calls) == {"error": "unknown tool drop_tables"}
    assert "error" in adv._call(tools, "list_flips", {"nonsense": 1}, results, calls)
    assert "error" in adv._call(tools, "capital_plan", {}, results, calls)          # required bankroll missing
    assert [c["name"] for c in calls] == ["drop_tables", "list_flips", "capital_plan"] and len(results) == 3
