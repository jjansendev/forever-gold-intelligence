"""A5: grounding of percentages, quantities and gold-per-hour figures, without false positives on levels, day
counts and numbers the user wrote."""
from __future__ import annotations

from goldintel.advisor.grounding import (find_claims, ground, prune_unverified, render_amounts, tool_numbers,
                                         unverified_claims)
from goldintel.fees import CUT_RATES

DATA = [{"opportunities": [{"name": "Sample Vial", "roi": 0.2418, "units_available": 7, "acquisition_cost": 91,
                            "expected_net_profit": 22, "est_days_to_sell": 6.9, "explanation": ["After the cut, ROI 24%."]}],
         "top": [{"zone": "Sample Peaks", "median_net_gph": 49559, "sessions": 1, "levels": [32]}],
         "plan": "Craft 4x Sample Healing Potion"}]


def spans(text, question=""):
    return [c.span for c in unverified_claims(text, tool_numbers(DATA, question))]


def test_claim_kinds():
    kinds = [(c.kind, c.value) for c in find_claims("Buy 450 units for 12g 5s (ROI 24%), x3, 20x, -15%")]
    assert ("qty", 450) in kinds and ("money", 120500) in kinds and ("pct", 24.0) in kinds
    assert ("qty", 3) in kinds and ("qty", 20) in kinds and ("pct", -15.0) in kinds


def test_percentages_grounded_from_ratios_and_text():
    assert spans("ROI 24%") == []                         # 0.2418 -> 24%
    assert spans("ROI 24.2%") == []
    assert spans("ROI 350%") == ["350%"]
    assert spans("the cut is " + f"{CUT_RATES['neutral'] * 100:g}%") == []      # the game's cut: a fact, not a claim
    assert spans("100% expected to sell") == []


def test_quantities_grounded_from_counts():
    assert spans("buy 7 units") == []
    assert spans("buy 450 units") == ["450 units"]
    assert spans("craft 4x") == []                         # from the tool's own plan text
    assert spans("x99 now") == ["x99"]


def test_gold_per_hour_is_money_checked():
    assert spans("about 4g 95s 59c/h") == [] and spans("about 5g/h") == []     # rounded display of 49559
    assert spans("about 37g per hour") == ["37g"]


def test_no_false_positives_on_levels_days_and_question_numbers():
    assert spans("At level 32, sells in 7 days; step 2 of 3.") == []
    assert spans("With your 500 gold and 25% of it in reserve", question="What can I do with 500 gold, keeping 25%?") == []
    assert spans("With your 500 gold") == ["500 gold"]     # not in the question: a claim


def test_render_flags_and_prune_removes_blocks_with_any_bad_figure():
    text, bad = render_amounts("ROI 350% on 22c.", tool_numbers(DATA))
    assert text == "ROI 350% [unverified] on 22c." and bad == ["350%"]
    answer = "1. **Sample Vial**: ROI 24%, 7 units.\n\n2. **Hype**: buy 450 units, ROI 300%."
    kept, removed = prune_unverified(answer, tool_numbers(DATA))
    assert removed == 1 and "Hype" not in kept and "Sample Vial" in kept


def test_backward_compatible_money_only_sets():
    text, bad = render_amounts("ROI 350% on 1s 50c", {150})
    assert bad == [] and "350%" in text                    # a bare set of amounts checks money only (briefing)
    _, bad = ground("Buy at 12g 5s and sell for 99g, ROI 500%.", [{"price": 120500}])
    assert bad == ["99g", "500%"]
