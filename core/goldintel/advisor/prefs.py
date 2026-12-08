"""Advisor preferences (A10): set ONLY explicitly (GET/POST /api/advisor/preferences, the advisor page), never
inferred from the conversation. Stored in user_setting "advisor.preferences".

  risk           low | medium | high | null     the default investment profile, and low risk ranks safer rows first
  capital_limit  copper | null                  rows costing more are marked over_capital_limit and ranked last
  solo           true | false                   you play alone: group content (dungeon guides) isn't suggested
  focus          any | flips | cross_ah | crafting | farming | vendor    ranked first in comparisons
"""
from __future__ import annotations

from typing import Any

SETTING = "advisor.preferences"
RISKS = ("low", "medium", "high")
FOCUS = ("any", "flips", "cross_ah", "crafting", "farming", "vendor")
DEFAULTS: dict[str, Any] = {"risk": None, "capital_limit": None, "solo": False, "focus": "any"}
RISK_PROFILE = {"low": "low_risk", "medium": "balanced", "high": "high_risk"}
MAX_CAPITAL = 10**12


def load_prefs(repo) -> dict:
    raw = repo.get_setting(SETTING) if repo is not None else None
    try:
        return validate_prefs(raw or {}, partial=True)
    except ValueError:
        return dict(DEFAULTS)


def validate_prefs(d: Any, *, partial: bool = False) -> dict:
    """Clean preferences, or ValueError naming the bad field. partial: unknown keys are dropped (stored data)."""
    if not isinstance(d, dict):
        raise ValueError("preferences must be an object")
    unknown = sorted(set(d) - set(DEFAULTS))
    if unknown and not partial:
        raise ValueError(f"unknown preference(s): {', '.join(unknown)}")
    out = dict(DEFAULTS)
    r = d.get("risk")
    if r not in (None, "") and r not in RISKS:
        raise ValueError(f"risk must be one of: {', '.join(RISKS)} (or empty)")
    out["risk"] = r or None
    c = d.get("capital_limit")
    if c not in (None, ""):
        if isinstance(c, str):
            from ..money import parse_money
            try:
                c = parse_money(c)
            except (ValueError, TypeError):
                raise ValueError("capital_limit must be an amount like 500g or a number of copper") from None
        if isinstance(c, bool) or not isinstance(c, (int, float)) or c < 0 or c > MAX_CAPITAL:
            raise ValueError("capital_limit must be an amount of copper from 0 up")
        out["capital_limit"] = int(c) or None
    s = d.get("solo", False)
    if not isinstance(s, bool):
        raise ValueError("solo must be true or false")
    out["solo"] = s
    f = d.get("focus") or "any"
    if f not in FOCUS:
        raise ValueError(f"focus must be one of: {', '.join(FOCUS)}")
    out["focus"] = f
    return out


def profile_for(prefs: dict, default: str = "balanced") -> str:
    return RISK_PROFILE.get(prefs.get("risk") or "", default)
