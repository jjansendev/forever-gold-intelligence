"""Umbral Market against Forever AH for one item at one house. No imports of the source modules, so both can use it
(sources/umbral_market.py's list and sources/forever_ah.py's item view) without an import cycle."""
from __future__ import annotations

from typing import Any


AGREE_PCT = 15.0


def compare(umbral: dict | None, fah: dict | None) -> dict:
    """Umbral Market against Forever AH for one item at one house: lowest buyout and the mid price each publishes
    (Umbral's market value = average of the cheapest 15% of units; Forever AH's p10 = 10th-percentile unit price: the
    two closest definitions). Calculated; `agree` is None when either side is missing (unknown, not a match)."""
    def gap(a: Any, b: Any) -> float | None:
        return None if not a or not b else round(100.0 * (a - b) / b, 1)
    u, f = umbral or {}, fah or {}
    low, mid = gap(u.get("minp"), f.get("min_unit")), gap(u.get("mkt"), f.get("p10_unit"))
    known = [abs(x) for x in (low, mid) if x is not None]
    return {"low_gap_pct": low, "mid_gap_pct": mid, "agree": None if not known else max(known) <= AGREE_PCT,
            "umbral_scan": u.get("scanned_at"), "fah_snapshot": f.get("snapshot_at"),
            "basis": f"lowest buyouts compared, and Umbral's market value against Forever AH's 10th-percentile price; "
                     f"they agree when both are within {AGREE_PCT:.0f}%. Snapshots can be up to an hour apart."}
