"""Data ages on cached pages (GB-039 / APP-004).

A page is built once and served from the response cache for up to STALE_MAX_S (30 min). Its rows'
`age` / `age_s` fields (seconds since the price was observed) were computed at build time, so a copy
served 18 minutes later still said "18 min ago" when the truth was 36. On serve, `shift_ages` returns
the page with every age moved on by the time since it was built, and a `live` row whose new age is
past its source's freshness window (market/history.py STALE_AFTER_MS) gains the `stale` flag it would
get if it were built now. The cached copy itself is never modified (copy-on-write along the changed
paths only, so an unchanged page costs one walk and no copies).
"""
from __future__ import annotations

from ..market.history import NEWEST_SCAN_MAX_MS, STALE_AFTER_MS

AGE_KEYS = ("age", "age_s")


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _stale_after_s(d: dict) -> float:
    src = d.get("source")
    if not isinstance(src, str):
        q = d.get("quote")
        src = q.get("source") if isinstance(q, dict) else None
    return STALE_AFTER_MS.get(src or "", NEWEST_SCAN_MAX_MS) / 1000


def shift_ages(o, add_s: int, _depth: int = 0):
    """`o` with every age field plus `add_s` seconds (and `stale` re-evaluated on live rows)."""
    if add_s <= 0 or _depth > 12:
        return o
    if isinstance(o, list):
        new = None
        for i, v in enumerate(o):
            nv = shift_ages(v, add_s, _depth + 1) if isinstance(v, (dict, list)) else v
            if nv is not v:
                if new is None:
                    new = list(o)
                new[i] = nv
        return o if new is None else new
    if not isinstance(o, dict):
        return o
    out = None
    for k, v in o.items():
        if k in AGE_KEYS and _num(v):
            nv = v + add_s
        elif isinstance(v, (dict, list)):
            nv = shift_ages(v, add_s, _depth + 1)
        else:
            continue
        if nv is not v:
            if out is None:
                out = dict(o)
            out[k] = nv
    if out is None:
        return o
    for basis_k, flags_k in (("basis", "flags"), ("trust_basis", "trust_flags")):
        age = out.get("age", out.get("age_s"))
        flags = out.get(flags_k)
        if (out.get(basis_k) == "live" and _num(age) and isinstance(flags, list) and "stale" not in flags
                and float(age) > _stale_after_s(out)):   # type: ignore[arg-type]
            out[flags_k] = flags + ["stale"]
    return out
