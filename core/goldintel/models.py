"""Plain data classes shared across modules (no ORM, no third-party deps)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

# Base reliability of each source type. Shown to users as a component of confidence.
SOURCE_RELIABILITY: dict[str, float] = {
    "blizzard_api": 0.95,   # official snapshot of the whole house
    "addon": 0.90,          # our own in-game scan
    "umbral": 0.85,         # Umbral Market's hourly house summary (from Blizzard's data; depth is modelled)
    "foreverah": 0.85,      # Forever AH's hourly market list (from Blizzard's data; depth is modelled)
    "ahfyi": 0.80,          # third-party player-contributed scans
    "everloot": 0.75,
    "csv": 0.60,
    "json": 0.60,
    "manual": 0.40,
}

TIME_LEFT_VALUES = ("SHORT", "MEDIUM", "LONG", "VERY_LONG", "UNKNOWN")


def make_item_key(item_id: int, variant: str | None = None) -> str:
    """Canonical item key. Variants (e.g. random suffixes) are never flattened into the base item."""
    if item_id <= 0:
        raise ValueError("item_id must be positive")
    return str(item_id) if not variant else f"{item_id}|{variant}"


def split_item_key(item_key: str) -> tuple[int, str | None]:
    base, _, variant = item_key.partition("|")
    return int(base), (variant or None)


@dataclass(frozen=True)
class ObservationIn:
    """One normalized auction observation, before persistence."""
    item_id: int
    quantity: int
    unit_buyout: int | None          # copper per unit; None for bid-only auctions
    auction_ref: str                 # source auction id or a deterministic entry hash
    variant: str | None = None
    item_level: int | None = None
    bid: int | None = None           # whole-stack copper
    time_left: str = "UNKNOWN"
    listing_count: int = 1
    # the exact stack buyout when the source gave one (GI-065): a stack that doesn't divide into whole copper
    # per unit (200 for 37c) keeps its true total; unit_buyout is then the floored unit, at least 1c
    buyout_total: int | None = None

    @property
    def item_key(self) -> str:
        return make_item_key(self.item_id, self.variant)

    @property
    def stack_buyout(self) -> int | None:
        if self.buyout_total is not None and self.unit_buyout is not None:
            return self.buyout_total
        return None if self.unit_buyout is None else self.unit_buyout * self.quantity


def unit_from_total(total: int | None, quantity: int) -> int | None:
    """The stored whole-copper unit for a stack total (GI-065): floored, but never 0 for a priced stack
    (the schema requires unit_buyout > 0); the exact total is kept beside it in stack_buyout."""
    if total is None or total <= 0 or quantity <= 0:
        return None
    return max(1, total // quantity)


def exact_unit(unit: int | None, stack: int | None, quantity: int | None) -> Any:
    """The true price per unit of a stored row (GI-065): stack_buyout / quantity when the row carries an exact
    stack total that the whole-copper unit doesn't reproduce (rows imported since GI-065), else unit_buyout
    unchanged (every older row stored stack_buyout = unit_buyout x quantity, so nothing old changes).
    Returns int | float | None (typed Any: it stands where whole-copper ints were, see market/stats.Listing)."""
    if unit is None:
        return None
    if stack and quantity and quantity > 0 and stack != unit * quantity:
        return stack / quantity
    return unit


def exact_row(row: dict) -> dict:
    """A stored row read for its price: unit_buyout becomes the exact unit (exact_unit) and the stack_buyout
    column it was read with is dropped, so the row has the shape it always had."""
    row["unit_buyout"] = exact_unit(row.get("unit_buyout"), row.pop("stack_buyout", None), row.get("quantity"))
    return row


# WoW UI markup in a name from outside the app (GI-112): colour |cAARRGGBB ... |r, links |H...|h[text]|h,
# textures |T...|t, atlases |A...|a, protected |K...|k, line breaks |n, and || for a literal pipe.
_WOW_MARKUP = re.compile(r"\|c[0-9A-Fa-f]{8}|\|c[nN][^:|]*:|\|r|\|H[^|]*\|h|\|h|\|T[^|]*\|t|\|A[^|]*\|a|\|K[^|]*\|k|\|n")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def clean_name(name):
    """A display name from an external source (data repo, Blizzard, Everloot, the addon) as plain text
    (GI-112): WoW markup is removed (a link keeps its visible text), control characters become spaces, and
    no '|' is left, so the name can never turn into markup in the game's text or break a data-file line.
    Non-strings and names without any of that come back unchanged."""
    if not isinstance(name, str) or not name:
        return name
    if "|" not in name and not _CONTROL.search(name):
        return name
    s = name.replace("||", "\ue000")             # an escaped pipe is a literal one: kept out of the markup pass
    s = _WOW_MARKUP.sub("", s)
    s = s.replace("|", "").replace("\ue000", "/")   # a lone pipe is dropped; a literal one becomes '/'
    s = _CONTROL.sub(" ", s)
    s = " ".join(s.split())
    if len(s) > 2 and s[0] == "[" and s[-1] == "]" and "[" not in s[1:-1]:
        s = s[1:-1]                             # a whole item link: "[Linen Cloth]" -> "Linen Cloth"
    return s


@dataclass
class Rejection:
    row_ref: str
    reason: str


@dataclass
class ParsedBatch:
    """Output of a source parser: observations plus anything rejected while parsing."""
    observations: list[ObservationIn] = field(default_factory=list)
    rejections: list[Rejection] = field(default_factory=list)
    observed_at: int | None = None   # ms; parser may supply it (e.g. from the payload)
    complete: bool = True


@dataclass
class BatchResult:
    batch_id: int | None
    accepted: int
    rejected: int
    duplicate_rows: int
    duplicate_batch: bool
    status: str
    rejections: list[Rejection] = field(default_factory=list)


# ── recipes (crafting/profit.py re-exports these; db/app_repo.recipes builds them) ─────────────
@dataclass(frozen=True)
class Reagent:
    item_id: int
    quantity: int


@dataclass(frozen=True)
class Output:
    item_id: int
    qty_min: int
    qty_max: int
    qty_expected: float | None = None    # verified expected yield; None -> midpoint (flagged)

    def expected(self) -> tuple[float, str | None]:
        if self.qty_expected is not None:
            return self.qty_expected, None
        if self.qty_min == self.qty_max:
            return float(self.qty_min), None
        return (self.qty_min + self.qty_max) / 2, (
            f"item {self.item_id}: expected yield unverified; using midpoint of {self.qty_min}-{self.qty_max}")


@dataclass(frozen=True)
class Recipe:
    recipe_id: int
    name: str
    profession: str
    reagents: tuple[Reagent, ...]
    outputs: tuple[Output, ...]
    required_skill: int | None = None
    source: str = "unknown"
    verification: str = "unverified"
