"""Disenchant value: what disenchanting one item yields, priced at your auction house.

Materials per disenchant come from Everloot's player-reported bands (item class, quality and an
item-level range -> average units of each material per disenchant; see sources/community.py).
Each material is valued at its market value now (else its 30-day median). The value is the average
outcome, before the AH cut on the materials; a single disenchant can give more or less.
"""
from __future__ import annotations

from typing import Callable

DE_CLASSES = (2, 4)            # weapons, armour
DE_QUALITIES = (2, 3, 4)       # uncommon, rare, epic
NOT_DISENCHANTABLE = {(2, 19)}  # (class, subclass) that can't be disenchanted on Forever: wands (seen in game)


def disenchantable_kind(class_id, subclass_id) -> bool:
    """Weapon or armour, and not a kind Forever refuses to disenchant (wands)."""
    return class_id in DE_CLASSES and (class_id, subclass_id) not in NOT_DISENCHANTABLE


class DisenchantTable:
    # band_id -> material -> (chance per disenchant or None, fewest units when it comes or None, most or None)
    detail: dict[str, dict[int, tuple[float | None, int | None, int | None]]]

    def __init__(self, repo) -> None:
        self.bands = [dict(b) for b in repo.query("SELECT * FROM disenchant_band")]
        self.mats: dict[str, list[tuple[int, float]]] = {}
        self.detail = {}
        for m in repo.query("SELECT band_id, item_id, chance, per_disenchant FROM disenchant_material"):
            self.mats.setdefault(m["band_id"], []).append((int(m["item_id"]), float(m["per_disenchant"])))
            ch = m["chance"]
            self.detail.setdefault(m["band_id"], {})[int(m["item_id"])] = (
                float(ch) if ch is not None and 0 < float(ch) <= 1 else None, None, None)

    def __bool__(self) -> bool:
        return bool(self.bands)

    def band(self, info: dict) -> dict | None:
        cls, q, lvl = info.get("class_id"), info.get("quality"), info.get("item_level")
        if cls not in DE_CLASSES or q not in DE_QUALITIES or not lvl:
            return None
        if not disenchantable_kind(cls, info.get("subclass_id")):
            return None
        for b in self.bands:
            if b["item_class"] == cls and b["quality"] == q and (b["min_level"] or 0) <= lvl <= (b["max_level"] or 999):
                return b
        return None

    def materials(self, info: dict) -> list[tuple[int, float]] | None:
        b = self.band(info)
        return self.mats.get(b["band_id"]) if b else None

    def typical(self, band_id: str) -> list[dict]:
        """The band's typical outcome per disenchant: [{item_id, per (average units), chance, lo, hi}]
        (chance / lo / hi None when the source doesn't say)."""
        det = self.detail.get(band_id) or {}
        out = []
        for mid, per in self.mats.get(band_id) or []:
            ch, lo, hi = det.get(mid) or (None, None, None)
            out.append({"item_id": mid, "per": per, "chance": ch, "lo": lo, "hi": hi})
        return out

    def value(self, info: dict, price: Callable[[int], int | None]) -> dict | None:
        """{'value', 'materials': [{item_id, per, chance, lo, hi, unit, value}], 'band', 'windows', 'priced_share',
        'rates'} (disenchanting/outcome.de_outcome before the cut); None if the item can't be disenchanted or no
        material has a price."""
        from ..disenchanting.outcome import de_outcome
        d = de_outcome(info, self, price, cut=0.0)
        return d if d and d["value"] is not None else None

    def export(self) -> list[list]:
        """Compact bands for the addon: [class, quality, minLevel, maxLevel, 'mat:per;mat:per']."""
        out = []
        for b in self.bands:
            mats = self.mats.get(b["band_id"])
            if mats and b["item_class"] in DE_CLASSES and b["quality"] in DE_QUALITIES:
                out.append([int(b["item_class"]), int(b["quality"]), int(b["min_level"] or 0), int(b["max_level"] or 999),
                            ";".join(f"{m}:{round(p, 3)}" for m, p in mats)])
        return out


# Classic's disenchant results (widely documented for Classic Era; Forever may differ), used when
# Everloot's player-reported bands aren't loaded. Armour: mostly dust; weapons: mostly essence.
# (min ilvl, max ilvl, dust, dust avg, lesser/greater essence, essence avg, shard)
_DUST = [(5, 15, 10940, 1.5, 10938, 1.5, None), (16, 20, 10940, 2.5, 10939, 1.5, 10978),
         (21, 25, 10940, 5.0, 10998, 1.5, 10978), (26, 30, 11083, 1.5, 11082, 1.5, 11084),
         (31, 35, 11083, 3.5, 11134, 1.5, 11138), (36, 40, 11137, 1.5, 11135, 1.5, 11139),
         (41, 45, 11137, 3.5, 11174, 1.5, 11177), (46, 50, 11176, 1.5, 11175, 1.5, 11178),
         (51, 55, 11176, 3.5, 16202, 1.5, 14343), (56, 60, 16204, 1.5, 16203, 1.5, 14344),
         (61, 65, 16204, 3.5, 16203, 2.5, 14344)]
# the quantity range behind an average: 1.5 -> 1-2, 2.5 -> 2-3, 3.5 -> 2-5, 5 -> 4-6 (Classic's ranges)
_RANGE = {1.5: (1, 2), 2.5: (2, 3), 3.5: (2, 5), 5.0: (4, 6)}
# Rare (blue): a shard, sometimes 2; Nexus Crystal now and then from level 56
_RARE = [(11, 25, 10978), (26, 30, 11084), (31, 35, 11138), (36, 40, 11139), (41, 45, 11177),
         (46, 50, 11178), (51, 55, 14343), (56, 70, 14344)]


class ClassicDisenchantTable(DisenchantTable):
    """Same interface as DisenchantTable, from the built-in Classic table above."""

    def __init__(self) -> None:  # noqa: D107 - no database
        self.bands, self.mats, self.detail = [], {}, {}
        for lo, hi, dust, dn, ess, en, shard in _DUST:
            for cls, (pd, pe) in ((4, (0.75, 0.20)), (2, (0.20, 0.75))):
                bid = f"classic-{cls}-2-{lo}"
                self.bands.append({"band_id": bid, "item_class": cls, "quality": 2, "min_level": lo, "max_level": hi,
                                   "label": f"Classic table, uncommon {'armour' if cls == 4 else 'weapon'} {lo}-{hi}",
                                   "windows": None})
                self.mats[bid] = [(dust, pd * dn), (ess, pe * en)] + ([(shard, 0.05)] if shard else [])
                self.detail[bid] = {dust: (pd, *_RANGE[dn]), ess: (pe, *_RANGE[en])}
                if shard:
                    self.detail[bid][shard] = (0.05, 1, 1)
        for lo, hi, shard in _RARE:
            for cls in (2, 4):
                bid = f"classic-{cls}-3-{lo}"
                self.bands.append({"band_id": bid, "item_class": cls, "quality": 3, "min_level": lo, "max_level": hi,
                                   "label": f"Classic table, rare {lo}-{hi}", "windows": None})
                self.mats[bid] = [(shard, 1.0)] + ([(20725, 0.005)] if lo >= 56 else [])
                self.detail[bid] = {shard: (1.0, 1, 1), **({20725: (0.005, 1, 1)} if lo >= 56 else {})}


class CombinedDisenchantTable(DisenchantTable):
    """Everloot's player-reported bands where they cover the item, the built-in Classic table where
    they don't (Everloot's bands cover only some level ranges; without this, everything outside them
    counted as "can't be disenchanted")."""

    def __init__(self, first: DisenchantTable, fallback: DisenchantTable) -> None:  # noqa: D107
        self.first, self.fallback = first, fallback
        self.bands = first.bands + fallback.bands
        self.mats = {**fallback.mats, **first.mats}
        self.detail = {**fallback.detail, **first.detail}

    def band(self, info: dict) -> dict | None:
        return self.first.band(info) or self.fallback.band(info)

    def export(self) -> list[list]:
        return self.first.export() + self.fallback.export()     # the addon takes the first match


def table_for(repo) -> DisenchantTable:
    """Everloot's bands where loaded (falling back to the Classic table for levels they don't cover),
    else the built-in Classic table."""
    t = DisenchantTable(repo)
    return CombinedDisenchantTable(t, ClassicDisenchantTable()) if t else ClassicDisenchantTable()


TABLE_LABEL = {"classic": "Classic disenchant table (built in; Forever may differ)",
               "everloot": "Everloot's player-reported disenchant results (Classic table where they have none)"}


def table_label(table) -> str:
    """What the typical rates come from (a table wrapped with your rates says what it wraps)."""
    base = getattr(table, "base", table)
    return TABLE_LABEL["classic" if isinstance(base, ClassicDisenchantTable) else "everloot"]


def skill_needed(item_level: int | None, quality: int | None) -> int | None:
    """Classic: the Enchanting skill an item of this level needs to be disenchanted."""
    if not item_level:
        return None
    for top, skill in ((20, 1), (25, 25), (30, 50), (35, 75), (40, 100), (45, 125), (50, 150), (55, 175),
                       (60, 200), (65, 225)):
        if item_level <= top:
            return skill
    return 275 if (quality or 0) >= 3 else 250
