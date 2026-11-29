"""Plain data classes shared across modules (no ORM, no third-party deps)."""
from __future__ import annotations

from dataclasses import dataclass, field

# Base reliability of each source type. Shown to users as a component of confidence.
SOURCE_RELIABILITY: dict[str, float] = {
    "blizzard_api": 0.95,   # official snapshot of the whole house
    "addon": 0.90,          # our own in-game scan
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

    @property
    def item_key(self) -> str:
        return make_item_key(self.item_id, self.variant)

    @property
    def stack_buyout(self) -> int | None:
        return None if self.unit_buyout is None else self.unit_buyout * self.quantity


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
