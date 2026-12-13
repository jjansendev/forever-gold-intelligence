"""Every advisor tool function runs against data (11_TEST_COVERAGE §7.5): an LLM-requested tool call must
return a JSON-serialisable result of the documented shape, accept exactly the parameters its schema
announces, validate what the model sends (A2), tag market rows with trust fields (A4), respect the selected
character (A6), and fail cleanly without data."""
from __future__ import annotations

import inspect
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from goldintel.advisor.advisor import Advisor, build_tools  # noqa: E402
from goldintel.advisor.eval.fixture import build_eval_db  # noqa: E402
from goldintel.advisor.tools import ToolInputError, validate_args  # noqa: E402
from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel.services import Services  # noqa: E402

EXPECTED = {
    # 0.27: the third-party sources (off in the fixture: an answer that says so) and the listings
    "get_item_across_houses": {"houses", "credits", "basis"},
    "get_deals_and_movers": {"found", "missing"},
    "price_shopping_list": {"lines", "total_priced", "complete", "note"},
    "get_item_market": {"item_key", "name", "market_value", "observed_at", "confidence", "buy_quote", "sell_quote",
                        "data_age", "basis"},
    "get_item_history": {"item_key", "name", "rows", "days_with_data", "data_age"},
    "list_flips": {"strategy", "opportunities", "evaluated", "fees"},
    "list_cross_ah_flips": {"houses", "opportunities", "evaluated", "skipped_reasons", "cut_rate"},
    "list_vendor_flips": {"vendor_to_ah", "ah_to_vendor", "scan_age_h", "cut_rate"},
    "list_swing_trades": {"opportunities", "skipped", "horizon_days"},
    "get_opportunities": {"rows", "total", "measure"},
    "compare_strategies": {"rows", "columns", "ranking"},
    "list_gold_guides": {"guides", "note"},
    "list_crafts": {"best", "unprofitable_count", "incomplete_count", "undervalued_materials", "recipes_considered"},
    "get_recipe": {"recipe_id", "name", "profession", "materials", "material_cost", "output_value", "complete"},
    "list_farms": {"top", "note", "sessions_recorded", "basis"},
    "get_character": {"character_id", "name", "level", "faction", "gold", "professions"},
    "get_inventory": {"character", "recorded", "items", "snapshot"},
    "get_shared_sales": {"rows", "days"},
    "get_track_record": {"strategies", "recent", "min_resolved"},
    "ledger_summary": {"range", "balances", "farming_gph_observed_raw"},
    "capital_plan": {"allocations", "summary"},
    # read-only views of what the app already computes (detailed checks: test_advisor_new_tools.py)
    "get_market_signals": {"shortage", "dips", "flow", "basis"},
    "get_listing_depth": {"item_key", "name", "units_listed", "cost_to_buy", "data_age", "confidence", "evidence"},
    "get_timing": {"item_key", "name", "hours", "weekdays", "data_age", "evidence"},
    "list_events": {"events", "note", "evidence"},
    "get_stock_health": {"summary", "overstocked", "no_demand_seen", "aged", "returns", "rules"},
    "list_disenchants": {"rows", "table", "has_enchanter", "cut_rate", "data_age"},
    "list_shuffles": {"shuffles", "recipes_known", "cut_rate", "basis"},
    "get_watchlist": {"watchlist"},
    "get_alerts": {"price_alerts", "deals", "deals_unseen"},
    "get_vendor_price": {"item_id", "name", "vendor_sell", "verification", "evidence", "note", "data_age"},
    "get_strategy_knowledge": {"strategies", "count", "updated"},
    # 0.21 services (detailed checks: test_advisor_wave3.py)
    "get_data_health": {"status", "reasons", "note"},
    "build_gold_plan": {"target_gold", "start_gold", "stages", "statement", "evidence", "assumptions"},
}
ARGS = {"get_item_market": {"item": "Sample Herb"}, "get_item_history": {"item": "Sample Herb"},
        "get_recipe": {"recipe": "Sample Healing Potion"}, "capital_plan": {"bankroll": 1_000_000},
        "get_listing_depth": {"item": "Sample Herb"}, "get_timing": {"item": "Sample Herb"},
        "get_vendor_price": {"item": "Sample Herb"}, "build_gold_plan": {"target": 5_000_000},
        "get_item_across_houses": {"item": "Sample Herb"}, "price_shopping_list": {"items": [{"item": "Sample Herb", "qty": 3}]}}


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    info = build_eval_db(str(tmp_path_factory.mktemp("adv") / "e.db"))
    s = Services(SQLiteRepository(info["path"]), lambda: info["clock"])
    yield s, info["characters"]
    s.repo.close()


@pytest.fixture(scope="module")
def svc(env):
    return env[0]


@pytest.fixture(scope="module")
def tools(env):
    s, chars = env
    return build_tools(s, None, chars["Testchar"], "balanced")


def test_every_tool_is_covered_and_its_schema_matches_its_function(tools):
    assert set(tools) == set(EXPECTED)
    for t in tools.values():
        sig = inspect.signature(t.fn)
        assert set(t.params) == set(sig.parameters), t.name           # the model can pass every param, no more
        required = {n for n, p in sig.parameters.items() if p.default is inspect.Parameter.empty}
        assert required == set(t.required), t.name
        spec = t.spec()
        assert spec["input_schema"]["additionalProperties"] is False
        if "limit" in t.params:
            assert (t.params["limit"]["minimum"], t.params["limit"]["maximum"]) == (1, 20)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_tool_returns_its_documented_shape(tools, name):
    out = tools[name].fn(**ARGS.get(name, {}))
    json.dumps(out, default=str)                                     # what the advisor sends to the model
    assert EXPECTED[name] <= set(out), (name, sorted(out))


def test_tools_fail_cleanly_without_data(tmp_path):
    s = Services(SQLiteRepository(str(tmp_path / "empty.db")))
    tools = build_tools(s, None, None, "balanced")
    adv = Advisor(s)
    results, calls = [], []
    for name in tools:
        out = adv._call(tools, name, ARGS.get(name, {}), results, calls)
        json.dumps(out, default=str)
        assert isinstance(out, dict), name
    assert results[list(tools).index("list_flips")] == {"error": "no market data imported yet"}
    assert tools["get_character"].fn()["selected"] is False
    s.repo.close()


# ── A2: the schema is enforced ─────────────────────────────────────────────────────────────────────
def test_validation_types_enums_clamps_and_unknown_args(tools):
    lf = tools["list_flips"]
    assert validate_args(lf, {"limit": 500}) == {"limit": 20}
    assert validate_args(lf, {"limit": 0}) == {"limit": 1}
    assert validate_args(lf, {"limit": "7"}) == {"limit": 7}                 # a number sent as text is fine
    assert validate_args(lf, {"limit": 3.0}) == {"limit": 3}
    assert validate_args(lf, None) == {}
    with pytest.raises(ToolInputError, match="whole number"):
        validate_args(lf, {"limit": "lots"})
    with pytest.raises(ToolInputError, match="whole number"):
        validate_args(lf, {"limit": True})
    with pytest.raises(ToolInputError, match="one of: conservative"):
        validate_args(lf, {"strategy": "yolo"})
    with pytest.raises(ToolInputError, match="unknown argument.*market_id.*accepts: strategy, limit"):
        validate_args(lf, {"market_id": "x"})
    with pytest.raises(ToolInputError, match="missing required argument.*item"):
        validate_args(tools["get_item_market"], {})
    with pytest.raises(ToolInputError, match="JSON object"):
        validate_args(lf, ["limit", 3])
    assert validate_args(tools["capital_plan"], {"bankroll": -5}) == {"bankroll": 0}
    assert validate_args(tools["compare_strategies"], {"kinds": "flip,farm"}) == {"kinds": ["flip", "farm"]}
    with pytest.raises(ToolInputError, match="values must be from"):
        validate_args(tools["compare_strategies"], {"kinds": ["lottery"]})


def test_bad_model_arguments_come_back_as_data_not_tracebacks(svc, tools):
    adv = Advisor(svc)
    results, calls = [], []
    out = adv._call(tools, "list_flips", {"limit": 5, "sql": "DROP TABLE item"}, results, calls)
    assert out == {"error": "list_flips: unknown argument(s) sql; it accepts: strategy, limit"}
    assert adv._call(tools, "shell", {}, results, calls)["error"].startswith("unknown tool shell; available:")
    out = adv._call(tools, "get_item_market", {"item": 12}, results, calls)       # coerced to text, then looked up
    assert "Traceback" not in json.dumps(out)


# ── A4: trust fields on every market row ──────────────────────────────────────────────────────────
def test_market_rows_carry_trust_fields(tools):
    for name, key in (("list_flips", "opportunities"), ("list_cross_ah_flips", "opportunities"),
                      ("list_crafts", "best"), ("list_farms", "top"), ("get_opportunities", "rows")):
        rows = tools[name].fn()[key]
        assert rows, name
        for r in rows:
            assert {"observed_at", "data_age", "basis", "confidence"} <= set(r), (name, sorted(r))
            assert r["data_age"].startswith("data ")
    stale = tools["get_item_market"].fn(item="Sample Stale Gem")
    assert stale["stale"] is True and stale["data_age"] == "data 20 days old" and stale["missing"]
    fresh = tools["get_item_market"].fn(item="Sample Vial")
    assert "stale" not in fresh and fresh["confidence"] > 0.5
    rec = tools["get_recipe"].fn(recipe="Sample Healing Potion")
    assert all({"data_age", "basis"} <= set(m) for m in rec["materials"])


# ── A6: the selected character ────────────────────────────────────────────────────────────────────
def test_character_filters_and_marks(env):
    s, chars = env
    low = build_tools(s, None, chars["Lowbie"], "balanced")
    farms = low["list_farms"].fn()
    assert farms["your_level"] == 8 and all(z["above_your_level"] for z in farms["top"])
    c = low["get_character"].fn()
    assert c["missing"] == ["professions", "inventory"] and c["gold"] == 25_000
    plan = low["capital_plan"].fn(bankroll=5_000_000)
    assert plan["over_your_gold"] is True and plan["your_gold"] == 25_000
    crafts = low["list_crafts"].fn()
    assert crafts["best"] == [] and "no professions recorded for Lowbie" in crafts["missing"]
    rich = build_tools(s, None, chars["Testchar"], "balanced")
    buckle = rich["get_recipe"].fn(recipe="Sample Iron Buckle")
    assert buckle["you"]["knows_recipe"] is False and buckle["you"]["has_profession"] is False
    assert buckle["profession"] == "Blacksmithing"
    nopro = build_tools(s, None, chars["Nopro"], "balanced")
    r = nopro["get_recipe"].fn(recipe="Sample Healing Potion")
    assert r["you"]["has_profession"] is None and "no professions recorded" in r["you"]["missing"]
    inv = nopro["get_inventory"].fn()
    assert inv["recorded"] is False and "no bags or bank recorded for Nopro" in inv["missing"]
    assert build_tools(s, None, None, "balanced")["get_inventory"].fn()["missing"].startswith("no character selected")
    # the board leaves out crafts of recipes the character doesn't know
    board = nopro["get_opportunities"].fn(limit=20)
    assert all(r.get("kind") not in ("craft", "shuffle") or not r.get("recipe_id") for r in board["rows"])


def test_recipe_tool_says_what_is_missing(tools):
    r = tools["get_recipe"].fn(recipe="Sample Moon Elixir")
    assert r["complete"] is False and r["expected_profit"] is None
    assert "Sample Moonpetal" in r["missing"]
    assert any(m["name"] == "Sample Moonpetal" and m["missing"] == "no price" for m in r["materials"])
    bad = tools["get_recipe"].fn(recipe="Recipe That Does Not Exist")
    assert bad["found"] is False and bad["missing"]
    loss = tools["get_recipe"].fn(recipe="Sample Bandage")
    assert loss["expected_profit"] < 0                                   # the Crafting page's view, sell-through included


def test_item_history_is_bounded(tools):
    h = tools["get_item_history"].fn(item="Sample Herb", days=60)
    assert 1 <= len(h["rows"]) <= 60 and h["rows"][-1]["date"] > h["rows"][0]["date"]
    short = tools["get_item_history"].fn(item="Sample New Dye", days=14)
    assert short["days_with_data"] == 1 and "too short" in short["missing"]


# ── A8: one comparison table ──────────────────────────────────────────────────────────────────────
def test_compare_strategies_is_deterministic_and_complete(tools, svc):
    a = tools["compare_strategies"].fn()
    b = tools["compare_strategies"].fn()
    strip = lambda d: [{k: v for k, v in r.items() if k not in ("data_age",)} for r in d["rows"]]  # noqa: E731
    assert strip(a) == strip(b)
    kinds = {r["strategy"] for r in a["rows"]}
    assert {"cross", "craft", "farm"} <= kinds
    for r in a["rows"]:
        assert {"strategy", "name", "profit", "gold_per_hour", "capital", "requirements", "risk", "confidence",
                "data_age"} <= set(r)
    farm = next(r for r in a["rows"] if r["strategy"] == "farm")
    assert farm["gold_per_hour"] and farm["profit"] is None
    assert "vendor" in a["missing"]                                      # nothing passes: said, not hidden
    only = tools["compare_strategies"].fn(kinds=["farm"])
    assert {r["strategy"] for r in only["rows"]} == {"farm"}


def test_preferences_rank_and_mark(env):
    s, chars = env
    from goldintel.advisor.prefs import SETTING
    s.repo.set_setting(SETTING, {"focus": "farming", "capital_limit": 500, "risk": "low"})
    try:
        t = build_tools(s, None, chars["Testchar"], "balanced")
        rows = t["compare_strategies"].fn()["rows"]
        assert rows[0]["strategy"] == "farm"
        assert any(r.get("over_capital_limit") for r in rows if (r.get("capital") or 0) > 500)
        assert t["get_character"].fn()["your_preferences"]["focus"] == "farming"
    finally:
        s.repo.set_setting(SETTING, None)
