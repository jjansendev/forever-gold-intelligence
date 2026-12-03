"""Money helpers. All money in the platform is integer copper (1g = 100s = 10,000c)."""
from __future__ import annotations

import math
import re

COPPER_PER_SILVER = 100
COPPER_PER_GOLD = 10_000

_MONEY_RE = re.compile(r"^\s*(?:(\d+)\s*g)?\s*(?:(\d+)\s*s)?\s*(?:(\d+)\s*c)?\s*$", re.IGNORECASE)
# "1.5g" / "2.55g" / "12.5s": how the dashboard writes short amounts (moneyText), so a shown amount can be
# typed back (TAB-APPA-006); rounded to whole copper. A trailing "/h" (an amount per hour) is allowed too.
_DECIMAL_RE = re.compile(r"^\s*(\d+\.\d+)\s*([gs])\s*$", re.IGNORECASE)
_PER_HOUR_RE = re.compile(r"\s*/\s*h(?:our)?\s*$", re.IGNORECASE)


def format_copper(copper: int | None) -> str:
    """Format copper as '12g 3s 4c'. None renders as 'n/a' (never as 0)."""
    if copper is None:
        return "n/a"
    sign = "-" if copper < 0 else ""
    c = abs(int(copper))
    g, rem = divmod(c, COPPER_PER_GOLD)
    s, c = divmod(rem, COPPER_PER_SILVER)
    parts = []
    if g:
        parts.append(f"{g}g")
    if s:
        parts.append(f"{s}s")
    if c or not parts:
        parts.append(f"{c}c")
    return sign + " ".join(parts)


def parse_money(text: str | int) -> int:
    """Parse '1g 2s 3c', '25s', '1.5g' / '2.5s' (rounded to copper), an optional trailing '/h', or a bare
    integer (copper). Raises ValueError otherwise."""
    if isinstance(text, int):
        return text
    s = _PER_HOUR_RE.sub("", str(text).strip())
    if s.isdigit():
        return int(s)
    dec = _DECIMAL_RE.match(s)
    if dec:
        from decimal import ROUND_HALF_UP, Decimal
        per = COPPER_PER_GOLD if dec.group(2).lower() == "g" else COPPER_PER_SILVER
        return int((Decimal(dec.group(1)) * per).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    m = _MONEY_RE.match(s)
    if not m or not any(m.groups()):
        raise ValueError(f"unrecognised money value: {text!r}")
    g, sv, c = (int(x) if x else 0 for x in m.groups())
    return g * COPPER_PER_GOLD + sv * COPPER_PER_SILVER + c


def ceil_copper(x: float) -> int:
    """Round a fractional copper amount up (used for fees, to be conservative)."""
    return int(math.ceil(x - 1e-9))
