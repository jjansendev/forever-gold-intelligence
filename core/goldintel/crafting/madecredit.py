"""What the items you make while levelling are worth to you, per craft: kept (nothing), sold to a
vendor, sold on the AH (after the cut) or disenchanted (the expected materials, priced at your house).

Disenchanting: only weapons and armour of uncommon quality or better that the disenchant table
covers (its item class / quality / item-level bands). The materials and their average units per
disenchant come from disenchanting/outcome.de_outcome (your own rates for the band where you have
them, blended or typical otherwise; labelled in 'rates'). The expected value is the sum over the
materials of (average units per disenchant x units made x the material's price at the
selected house). Materials are valued after the AH cut (you'd sell them), or at full market value
when you'd keep them for your own Enchanting (labelled). A material without a price adds nothing
(labelled); if none is priced the item gets no disenchant credit. Prices are never invented.
"""
from __future__ import annotations

from typing import Callable

from ..market.disenchant import DE_CLASSES, DE_QUALITIES, NOT_DISENCHANTABLE, skill_needed

MODES = ("none", "vendor", "ah", "de", "best")
METHOD_LABEL = {"current_market": "AH market value now", "historical_median_30d": "30-day median",
                "last_seen": "last seen on the AH", "vendor": "vendor price"}


def item_facts(item_row: dict | None, catalog_row: dict | None) -> dict:
    """Class / quality / item level: Forever's client data (catalog_item) first, else the item table."""
    out = {}
    for k in ("class_id", "subclass_id", "quality", "item_level"):
        v = (catalog_row or {}).get(k)
        out[k] = v if v is not None else (item_row or {}).get(k)
    return out


def de_eligibility(facts: dict, table) -> tuple[bool, str]:
    """(can it be disenchanted, why / why not), by the disenchant table's own rules."""
    cls, q, lvl = facts.get("class_id"), facts.get("quality"), facts.get("item_level")
    if cls is None or q is None:
        return False, "item class / quality unknown (no item data yet): can't tell if it disenchants"
    if cls not in DE_CLASSES:
        return False, "not a weapon or armour: can't be disenchanted"
    if (cls, facts.get("subclass_id")) in NOT_DISENCHANTABLE:
        return False, "wands can't be disenchanted"
    if q not in DE_QUALITIES:
        return False, "below uncommon (green) quality: can't be disenchanted" if q < 2 else \
            "quality the disenchant table doesn't cover"
    if not lvl:
        return False, "item level unknown: can't tell what it disenchants into"
    if not table.materials(facts):
        return False, f"no disenchant band for item level {lvl} in the table"
    return True, "disenchantable"


def de_value(facts: dict, qty: int, table, price: Callable[[int], object | None], *, cut: float,
             keep_mats: bool = False, enchanting_skill: int | None = None,
             names: Callable[[int], str] | None = None) -> dict:
    """The expected disenchant result of `qty` made items. price(item_id) -> PricePoint-like
    (value, method, observed_at) or None. 'each' / 'value' are None when no material is priced."""
    ok, why = de_eligibility(facts, table)
    skill = skill_needed(facts.get("item_level"), facts.get("quality")) if ok else None
    out = {"eligible": ok, "why": why, "skill": skill, "skill_ok": None, "needs": None, "materials": [],
           "market_each": None, "each": None, "value": None, "priced_share": None, "unpriced": [],
           "basis": None, "band": None, "rates": None}
    if not ok:
        return out
    if skill is not None:
        out["skill_ok"] = enchanting_skill is not None and enchanting_skill >= skill
        if not out["skill_ok"]:
            out["needs"] = f"needs Enchanting {skill}" + (f" (you have {enchanting_skill})" if enchanting_skill else "")
    # the one disenchant outcome (disenchanting/outcome.py): your rates where you have them, labelled
    from ..disenchanting.outcome import de_outcome
    o = de_outcome(facts, table, price, cut=cut) or {"materials": [], "band": None, "rates": None}
    out["band"] = o["band"]
    out["rates"] = o["rates"]
    total, priced, weight = 0.0, 0.0, 0.0
    for m in o["materials"]:
        mid, per = m["item_id"], m["per"]
        p = price(mid)
        weight += per
        row = {"item_id": mid, "name": names(mid) if names else None, "per": round(per, 3),
               "chance": m["chance"], "lo": m["lo"], "hi": m["hi"],
               "expected": round(per * qty, 3), "unit": None, "basis": None, "observed_at": None, "value": None}
        if p is not None and getattr(p, "value", None):
            row.update(unit=int(p.value), basis=METHOD_LABEL.get(p.method, p.method), observed_at=p.observed_at,
                       value=round(per * p.value))
            total += per * p.value
            priced += per
        else:
            row["basis"] = "no price at this house: counted as 0"
            out["unpriced"].append(mid)
        out["materials"].append(row)
    out["priced_share"] = round(priced / weight, 3) if weight else 0.0
    if not priced:
        out["basis"] = "no price for any of its materials at this house: no disenchant credit"
        return out
    each = total if keep_mats else total * (1 - cut)
    out.update(market_each=round(total), each=round(each), value=round(each * qty),
               basis=("materials at full market value (kept for your own Enchanting, no AH cut)" if keep_mats
                      else f"materials at market value after the {round(cut * 100)}% AH cut (as if you sell them)")
               + ("" if not out["unpriced"] else f"; {len(out['unpriced'])} material(s) without a price counted as 0"))
    return out


def pick(mode: str, vendor: int | None, ah: int | None, de: int | None,
         de_ok: bool = True) -> tuple[str | None, int]:
    """(what's used, credit for all units made) for the plan's choice. 'ah' never goes below vendor
    (the long-standing planner rule); 'best' takes the highest known of the three per item.
    de_ok False (GI-049: no character on the account has Enchanting at the skill the item needs): the
    disenchant value is never credited; 'de' falls back to the better of the AH and the vendor."""
    vendor, ah, de = vendor or 0, ah or 0, de or 0
    if not de_ok:
        de = 0
        if mode == "de":
            mode = "ah"
    if mode == "vendor":
        return ("vendor", vendor) if vendor else (None, 0)
    if mode == "ah":
        if ah and ah >= vendor:
            return "ah", ah
        return ("vendor", vendor) if vendor else (None, 0)
    if mode == "de":
        return ("de", de) if de else (None, 0)
    if mode == "best":
        best = max((("de", de), ("ah", ah), ("vendor", vendor)), key=lambda kv: kv[1])
        return best if best[1] else (None, 0)
    return None, 0
