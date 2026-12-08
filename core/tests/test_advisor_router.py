"""A1/A9: the router picks the tools a question needs, including follow-ups on the previous answer."""
from __future__ import annotations

import pytest

from goldintel.advisor.router import compose, item_candidate, plan

FLIPS = [{"kind": "flip", "name": "Sample Vial", "numbers": {"cost": 91, "profit": 22}, "risk": "low"}]
CRAFTS = [{"kind": "craft", "name": "Sample Healing Potion", "numbers": {"cost": 843, "profit": 604}}]


def tools(q, last=None, names=(None, None), char=True):
    return [(n, a) for n, a in plan(q, has_character=char, last=last, names=names).calls]


@pytest.mark.parametrize("q,names,want", [
    ("How much is Sample Herb worth?", ("Sample Herb", None), [("get_item_market", {"item": "Sample Herb"})]),
    ("price of Sample Potion", ("Sample Potion", None), [("get_item_market", {"item": "Sample Potion"})]),
    ("price history of Sample Herb last week", ("Sample Herb", None),
     [("get_item_history", {"item": "Sample Herb", "days": 7}), ("get_item_market", {"item": "Sample Herb"})]),
    ("How much is Linen Cloth worth?", (None, None), [("get_item_market", {"item": "Linen Cloth"})]),
    ("Should I craft Sample Bandage?", ("Sample Bandage", "Sample Bandage"),
     [("get_recipe", {"recipe": "Sample Bandage"}), ("get_character", {})]),
    ("Neutral to faction flips?", (None, None), [("list_cross_ah_flips", {})]),
    ("What should I do with 500 gold?", (None, None), [("capital_plan", {"bankroll": 5_000_000}), ("get_character", {})]),
    ("I have 1.5k gold to invest", (None, None), [("capital_plan", {"bankroll": 15_000_000}), ("get_character", {})]),
    ("Any vendor flips?", (None, None), [("list_vendor_flips", {})]),
    ("Any swing trades?", (None, None), [("list_swing_trades", {})]),
    ("best opportunities?", (None, None), [("get_opportunities", {})]),
    ("How accurate were your predictions?", (None, None), [("get_track_record", {})]),
    ("What are other players selling?", (None, None), [("get_shared_sales", {})]),
    ("What's in my bags?", (None, None), [("get_inventory", {}), ("get_character", {})]),
    ("Should I farm or craft?", (None, None), [("compare_strategies", {"kinds": ["craft", "farm"]}), ("get_character", {})]),
    ("Is Sample Marsh worth farming?", (None, None), [("list_farms", {"limit": 5}), ("get_character", {})]),
    ("hello", (None, None), [("get_character", {}), ("compare_strategies", {})]),
])
def test_plans(q, names, want):
    assert tools(q, names=names) == want


def test_no_character_asks_for_one():
    assert tools("hello", char=False) == [("get_character", {})]


def test_followups_need_a_previous_answer():
    assert tools("Which one is safer?", FLIPS) == [("list_flips", {"limit": 10})]
    assert tools("Is there a cheaper alternative?", CRAFTS) == [("list_crafts", {"limit": 10})]
    assert tools("What if I have 500 gold?", FLIPS) == [("capital_plan", {"bankroll": 5_000_000}), ("get_character", {})]
    assert tools("Compare that with farming", CRAFTS) == [("compare_strategies", {"kinds": ["craft", "farm"]}),
                                                          ("get_character", {})]
    assert tools("Which one is safer?", [{"kind": "recipe", "name": "X"}]) == [("compare_strategies", {})]
    assert tools("Which one is safer?") != [("list_flips", {"limit": 10})]           # nothing to refer to


def test_item_candidate_skips_strategy_questions():
    assert item_candidate("How much is Linen Cloth worth?") == "Linen Cloth"
    assert item_candidate("Is Sample Marsh worth farming?") is None
    assert item_candidate("How much gold should I keep?") is None


def test_compose_says_what_is_missing_and_never_invents():
    p = plan("hello", has_character=False)
    text, recs = compose("hello", [("get_character", {}, {"selected": False, "characters": [{"name": "A"}]})], 0, p)
    assert "No character selected" in text and recs == []
    text, _ = compose("x", [("list_flips", {}, {"error": "no market data imported yet"})], 0, p)
    assert "no market data imported yet" in text
