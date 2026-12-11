"""Guard (static, over web/app.js): every list cell that renders a demand rate goes through the marker-aware helper
rateCell (directly or through soldCell), so a rate that is TSM's figure, or blended with it, can never show without
its "ext" mark. The only exceptions are the External sales card's own tables, whose every number IS TSM's figure
under its source label with the card's credits (xsTrend, externalSalesItemView)."""
from __future__ import annotations

import re
from pathlib import Path

APP = (Path(__file__).resolve().parents[2] / "web" / "app.js").read_text(encoding="utf-8")
LINES = APP.splitlines()
RATE_KEYS = ("sold_per_day", "liquidity_units_per_day")     # list-row demand rates (market/demand.external_keys rows)
ALLOWED_FUNCS = {"xsTrend", "externalSalesItemView"}
TOP = re.compile(r"^(?:async\s+)?function\s+(\w+)|^const\s+(\w+)\s*=|^route\(\"(\w+)\"")


def _enclosing(i: int) -> str | None:
    for j in range(i, -1, -1):
        m = TOP.match(LINES[j])
        if m:
            return next(g for g in m.groups() if g)
    return None


def test_every_rate_column_renders_through_the_marker_helper():
    seen = 0
    for i, line in enumerate(LINES):
        for key in RATE_KEYS:
            if f'key: "{key}"' not in line:
                continue
            seen += 1
            if _enclosing(i) in ALLOWED_FUNCS:
                continue
            assert "render: soldCell" in line or "rateCell(" in line, f"web/app.js:{i + 1}: a {key} column must render " \
                                                                      "through soldCell / rateCell (the ext mark)"
    assert seen >= 7, "the rate columns were not found: has the column syntax changed?"


def test_no_rate_is_formatted_outside_the_helper():
    for i, line in enumerate(LINES):
        if re.search(r"perDay\(\s*\w+\.(sold_per_day|liquidity_units_per_day)\s*\)", line) or \
                re.search(r"\.liquidity_units_per_day\s*\?\?", line):
            assert _enclosing(i) in ALLOWED_FUNCS, f"web/app.js:{i + 1}: format the rate with rateCell, not by hand"


def test_the_helpers_carry_the_mark():
    rate = re.search(r"function rateCell\([^)]*\) \{(.*?)\n\}", APP, re.S)
    assert rate and "xsMark(" in rate.group(1), "rateCell must add xsMark"
    assert re.search(r"const soldCell = \(r\) => rateCell\(r\.sold_per_day, r", APP), "soldCell goes through rateCell"
    pill = re.search(r"function demandPill\([^)]*\) \{(.*?)\n\}", APP, re.S)
    assert pill and "xsMark(" in pill.group(1), "the flips demand pill shows the mark too"
    assert "XS_CREDITS" not in APP, "no fixed fallback credits: every payload that marks a figure carries its own"
