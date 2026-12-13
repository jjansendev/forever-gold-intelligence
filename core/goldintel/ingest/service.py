"""Ingestion service: parse -> validate -> dedup -> persist, with full accounting of what was
accepted, rejected or ignored as duplicate. Nothing is dropped silently."""
from __future__ import annotations

import hashlib
import sqlite3
from typing import Callable

from ..db.repository import Repository, now_ms
from ..models import BatchResult, ObservationIn, ParsedBatch, Rejection, TIME_LEFT_VALUES
from . import parsers

# Classic-era gold cap (2^31-1 copper, ~214k gold). Prices above this are physically impossible
# on the classic money model; Forever's cap is UNVERIFIED, so the limit is configurable.
DEFAULT_MAX_UNIT_COPPER = 2_147_483_647
SQLITE_MAX = 2 ** 63 - 1
FUTURE_SKEW_MS = 5 * 60 * 1000

PARSERS: dict[str, Callable[[bytes], ParsedBatch]] = {
    "blizzard_api": parsers.parse_blizzard_house,
    "ahfyi": parsers.parse_ahfyi_book,
    "csv": parsers.parse_csv,
    "json": parsers.parse_json_observations,
}


def _umbral(raw: bytes) -> ParsedBatch:
    from ..sources.umbral_market import parse_summary      # imported late: that module imports this package
    return parse_summary(raw)


PARSERS["umbral"] = _umbral


def _foreverah(raw: bytes) -> ParsedBatch:
    from ..sources.foreverah_summary import parse_summary   # its own module: no import cycle
    return parse_summary(raw)


PARSERS["foreverah"] = _foreverah


def validate(o: ObservationIn, max_unit: int = DEFAULT_MAX_UNIT_COPPER) -> str | None:
    if o.item_id <= 0:
        return "item_id must be positive"
    # an out-of-range number is a rejected row, not an OverflowError that aborted the import (GB-114)
    for name, v in (("item_id", o.item_id), ("quantity", o.quantity), ("listing_count", o.listing_count),
                    ("item_level", o.item_level), ("bid", o.bid)):
        if v is not None and not -SQLITE_MAX <= v <= SQLITE_MAX:
            return f"{name} out of range"
    if o.stack_buyout is not None and o.stack_buyout > SQLITE_MAX:
        return "stack buyout out of range"
    if o.buyout_total is not None and o.buyout_total <= 0:
        return "stack buyout must be positive"
    if o.quantity <= 0:
        return "quantity must be positive"
    if o.listing_count <= 0:
        return "listing_count must be positive"
    if o.unit_buyout is not None and o.unit_buyout <= 0:
        return "unit_buyout must be positive (use null for bid-only)"
    if o.unit_buyout is not None and o.unit_buyout > max_unit:
        return f"unit_buyout {o.unit_buyout} exceeds plausibility limit {max_unit}"
    if o.bid is not None and o.bid < 0:
        return "bid must be non-negative"
    if o.time_left not in TIME_LEFT_VALUES:
        return f"time_left must be one of {TIME_LEFT_VALUES}"
    return None


class IngestService:
    def __init__(self, repo: Repository, clock: Callable[[], int] = now_ms,
                 max_unit_copper: int = DEFAULT_MAX_UNIT_COPPER) -> None:
        self.repo, self.clock, self.max_unit = repo, clock, max_unit_copper

    def import_bytes(self, source: str, raw: bytes, *, market_id: str, observed_at: int | None = None,
                     complete: bool | None = None, note: str | None = None,
                     scope: str = "all", parser: str | None = None) -> BatchResult:
        """parser: payload format if it differs from the source (e.g. source 'ahfyi' stored from our JSON format).
        scope: what the payload claims to cover ('all', 'items', 'commodities', or 'item-list' for
        targeted searches). Absence of an item only means 'sold out' within a complete batch of the same scope."""
        fmt = parser or source
        if fmt not in PARSERS:
            raise ValueError(f"unknown format {fmt!r}; expected one of {sorted(PARSERS)}")
        from ..models import SOURCE_RELIABILITY
        if source not in SOURCE_RELIABILITY:
            raise ValueError(f"unknown source {source!r}")
        if self.repo.get_market(market_id) is None:
            raise ValueError(f"unknown market {market_id!r}; register it first")
        sha = hashlib.sha256(source.encode() + b"\0" + market_id.encode() + b"\0" + raw).hexdigest()
        existing = self.repo.batch_exists(sha)
        if existing is not None:
            return BatchResult(existing, 0, 0, 0, True, "duplicate")
        parsed = PARSERS[fmt](raw)  # ParseError propagates: whole payload unusable
        return self._persist(source, sha, parsed, market_id, observed_at, complete, note, scope)

    def import_manual(self, observations: list[ObservationIn], *, market_id: str, observed_at: int,
                      note: str | None = None) -> BatchResult:
        """Manually entered observations (lowest base confidence)."""
        if self.repo.get_market(market_id) is None:
            raise ValueError(f"unknown market {market_id!r}")
        payload = repr((market_id, observed_at, sorted(map(repr, observations)))).encode()
        sha = hashlib.sha256(b"manual\0" + payload).hexdigest()
        if (existing := self.repo.batch_exists(sha)) is not None:
            return BatchResult(existing, 0, 0, 0, True, "duplicate")
        return self._persist("manual", sha, ParsedBatch(observations=list(observations)),
                             market_id, observed_at, True, note, "item-list")

    def _persist(self, source: str, sha: str, parsed: ParsedBatch, market_id: str,
                 observed_at: int | None, complete: bool | None, note: str | None,
                 scope: str = "all") -> BatchResult:
        ts = observed_at if observed_at is not None else parsed.observed_at
        if ts is None:
            raise ValueError("observed_at is required (no timestamp in payload); refusing to guess")
        if ts > self.clock() + FUTURE_SKEW_MS:
            raise ValueError("observed_at is in the future")
        rejections: list[Rejection] = list(parsed.rejections)
        good: list[ObservationIn] = []
        for i, o in enumerate(parsed.observations):
            reason = validate(o, self.max_unit)
            if reason:
                rejections.append(Rejection(o.auction_ref or f"obs{i}", reason))
            else:
                good.append(o)
        is_complete = parsed.complete if complete is None else complete
        from ..writer import background
        conn = getattr(self.repo, "conn", None)
        with background(f"{source} snapshot", conn=conn):     # one write turn: your saves queue ahead (P4-01)
            # GB-097: the duplicate check again inside the turn (another importer may have stored the same
            # payload since the check above), and a UNIQUE(content_sha256) race is a duplicate, not an error
            existing = self.repo.batch_exists(sha)
            if existing is not None:
                return BatchResult(existing, 0, 0, 0, True, "duplicate")
            try:
                res = self.repo.write_batch(source=source, content_sha256=sha, market_id=market_id,
                                            observed_at=ts, complete=is_complete, observations=good,
                                            rejections=rejections, note=note, scope=scope)
            except sqlite3.IntegrityError as e:
                existing = self.repo.batch_exists(sha) if "content_sha256" in str(e) or "UNIQUE" in str(e) else None
                if existing is None:
                    raise
                return BatchResult(existing, 0, 0, 0, True, "duplicate")
        if res.batch_id and not res.duplicate_batch and hasattr(self.repo, "conn"):
            from ..market.pairing import defer_snapshot_pairing
            if defer_snapshot_pairing(self.repo, res.batch_id):     # after the commit, on the job thread (P4-01)
                return res
            try:
                from ..market.hours import record_batch
                record_batch(self.repo, res.batch_id, commit=False)   # hour-of-day slots (market/hours.py), once
            except Exception as e:  # noqa: BLE001 - the hour profile must never stop an import
                import logging
                logging.getLogger("goldintel.hours").warning("hourly rollup of batch %s: %s", res.batch_id, e)
            from ..market.demand import record_pair
            record_pair(self.repo, res.batch_id)        # demand is worked out once, here, not per page view
            from ..market.flow import record_flow
            record_flow(self.repo, res.batch_id)        # supply in/out (market/flow.py), also once
        return res
