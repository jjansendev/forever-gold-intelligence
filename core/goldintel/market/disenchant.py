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


class DisenchantTable:
    def __init__(self, repo) -> None:
        self.bands = [dict(b) for b in repo.query("SELECT * FROM disenchant_band")]
        self.mats: dict[str, list[tuple[int, float]]] = {}
        for m in repo.query("SELECT band_id, item_id, per_disenchant FROM disenchant_material"):
            self.mats.setdefault(m["band_id"], []).append((int(m["item_id"]), float(m["per_disenchant"])))

    def __bool__(self) -> bool:
        return bool(self.bands)

    def band(self, info: dict) -> dict | None:
        cls, q, lvl = info.get("class_id"), info.get("quality"), info.get("item_level")
        if cls not in DE_CLASSES or q not in DE_QUALITIES or not lvl:
            return None
        for b in self.bands:
            if b["item_class"] == cls and b["quality"] == q and (b["min_level"] or 0) <= lvl <= (b["max_level"] or 999):
                return b
        return None

    def materials(self, info: dict) -> list[tuple[int, float]] | None:
        b = self.band(info)
        return self.mats.get(b["band_id"]) if b else None

    def value(self, info: dict, price: Callable[[int], int | None]) -> dict | None:
        """{'value', 'materials': [{item_id, per, unit, value}], 'band', 'windows', 'priced_share'}; None if the
        item can't be disenchanted or no material has a price."""
        b = self.band(info)
        mats = self.mats.get(b["band_id"]) if b else None
        if not mats:
            return None
        rows, total, priced, weight = [], 0.0, 0.0, 0.0
        for mid, per in mats:
            unit = price(mid)
            weight += per
            if unit:
                total += per * unit
                priced += per
            rows.append({"item_id": mid, "per": round(per, 3), "unit": unit,
                         "value": round(per * unit) if unit else None})
        if not priced:
            return None
        return {"value": round(total), "materials": rows, "band": b.get("label") or b["band_id"],
                "windows": b.get("windows"), "priced_share": round(priced / weight, 3) if weight else 0.0}

    def export(self) -> list[list]:
        """Compact bands for the addon: [class, quality, minLevel, maxLevel, 'mat:per;mat:per']."""
        out = []
        for b in self.bands:
            mats = self.mats.get(b["band_id"])
            if mats and b["item_class"] in DE_CLASSES and b["quality"] in DE_QUALITIES:
                out.append([int(b["item_class"]), int(b["quality"]), int(b["min_level"] or 0), int(b["max_level"] or 999),
                            ";".join(f"{m}:{round(p, 3)}" for m, p in mats)])
        return out
