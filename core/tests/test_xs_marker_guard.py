"""Guard (static, over web/app.js): every list cell that renders a demand rate goes through the marker-aware helper
rateCell (directly or through a renderer that calls it: soldCell, demandCell), so a rate that is TSM's figure, or
blended with it, can never show without its "ext" mark; a rate written into a sentence or tooltip goes through
xsRateText (the mark's meaning in words). The only exceptions are the External sales card's own tables, whose every
number IS TSM's figure under its source label with the card's credits (xsTrend, externalSalesItemView).

Credits: list payloads that are bare arrays (/api/items) carry no `credits`; their credits come from the rows' kinds
in ONE helper, xsCreditsForRows, which is the only place the provider links may be written."""
from __future__ import annotations

import re
from pathlib import Path

APP = (Path(__file__).resolve().parents[2] / "web" / "app.js").read_text(encoding="utf-8")
LINES = APP.splitlines()
# list-row demand rates (market/demand.external_keys rows, the scanner's /api/items rows, inventory sizing)
RATE_KEYS = ("sold_per_day", "liquidity_units_per_day", "demand_per_day", "sizing_per_day")
ALLOWED_FUNCS = {"xsTrend", "externalSalesItemView"}
# renderers that put a rate through rateCell (checked below)
RATE_RENDERERS = ("soldCell", "demandCell")
TOP = re.compile(r"^(?:async\s+)?function\s+(\w+)|^const\s+(\w+)\s*=|^route\(\"(\w+)\"")
KEYS = "|".join(RATE_KEYS)


def _enclosing(i: int) -> str | None:
    for j in range(i, -1, -1):
        m = TOP.match(LINES[j])
        if m:
            return next(g for g in m.groups() if g)
    return None


def _body(name: str) -> str:
    m = re.search(r"(?:function " + name + r"\([^)]*\) \{|const " + name + r" = \([^)]*\) =>)(.*?)\n\s*\}?\n", APP, re.S)
    assert m, f"{name} not found in web/app.js"
    return m.group(1)


def test_every_rate_column_renders_through_the_marker_helper():
    seen = {k: 0 for k in RATE_KEYS}
    for i, line in enumerate(LINES):
        for key in RATE_KEYS:
            if f'key: "{key}"' not in line:
                continue
            seen[key] += 1
            if _enclosing(i) in ALLOWED_FUNCS:
                continue
            ok = "rateCell(" in line or any(re.search(r"render: (\(\w+\) => )?" + f + r"\b", line) for f in RATE_RENDERERS)
            assert ok, f"web/app.js:{i + 1}: a {key} column must render through rateCell / {' / '.join(RATE_RENDERERS)} (the ext mark)"
    assert sum(seen.values()) >= 14, f"the rate columns were not found: has the column syntax changed? {seen}"
    assert all(seen.values()), f"a rate key is no longer rendered anywhere: drop it from RATE_KEYS? {seen}"


def test_every_rate_renderer_carries_the_mark():
    for name in RATE_RENDERERS:
        assert "rateCell(" in _body(name), f"{name} must render its rate through rateCell"


def test_no_rate_is_formatted_outside_the_helper():
    """No rate key formatted by hand: perDay(x.key), x.key ?? ..., or ${x.key} in a template (use rateCell / xsRateText)."""
    pats = [re.compile(r"perDay\(\s*[\w.]+\.(" + KEYS + r")\s*\)"), re.compile(r"\.(" + KEYS + r")\s*\?\?(?!\s*-1\b)"),
            re.compile(r"\$\{\s*[\w.]+\.(" + KEYS + r")\s*\}")]
    for i, line in enumerate(LINES):
        if any(p.search(line) for p in pats):
            assert _enclosing(i) in ALLOWED_FUNCS, f"web/app.js:{i + 1}: format the rate with rateCell / xsRateText, not by hand"


def test_the_helpers_carry_the_mark():
    rate = re.search(r"function rateCell\([^)]*\) \{(.*?)\n\}", APP, re.S)
    assert rate and "xsMark(" in rate.group(1), "rateCell must add xsMark"
    assert re.search(r"const soldCell = \(r\) => rateCell\(r\.sold_per_day, r", APP), "soldCell goes through rateCell"
    pill = re.search(r"function demandPill\([^)]*\) \{(.*?)\n\}", APP, re.S)
    assert pill and "xsMark(" in pill.group(1), "the flips demand pill shows the mark too"
    text = re.search(r"const xsRateText = (.*)", APP)
    assert text and "XS_MARK[" in text.group(1), "xsRateText says the mark's meaning in words"
    mark = re.search(r"function xsMark\([^)]*\) \{(.*?)\n\}", APP, re.S)
    assert mark and '"data-csv": ""' in mark.group(1), "the mark stays out of a CSV, so a marked rate exports as a number"


def test_fallback_credits_live_in_one_helper():
    """The provider links are written once, in xsCreditsForRows (the credits of bare-array payloads); every other
    surface shows the payload's own credits."""
    body = re.search(r"function xsCreditsForRows\([^)]*\) \{(.*?)\n\}", APP, re.S)
    assert body, "xsCreditsForRows not found"
    for url in ("https://umbralmarket.com/forever", "https://tradeskillmaster.com"):
        assert url in body.group(1), f"xsCreditsForRows must hold the {url} credit"
        assert APP.count(f'"{url}"') == 1, f"the {url} credit is written outside xsCreditsForRows"
    assert "XS_CREDITS" not in APP, "no second credits constant"
