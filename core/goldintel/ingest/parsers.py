"""Source parsers. Each turns raw bytes into a ParsedBatch and never touches the database.

Formats implemented here are taken from verified documentation (2026-11-24):
- Blizzard Forever house auctions/commodities: Retail entry shape
  (id, item{id, bonus_lists?, modifiers?}, buyout?, bid?, quantity, unit_price?, time_left).
  Source: blizzard.pinta.land/forever/auctions. The endpoint is UNDOCUMENTED by Blizzard,
  so the parser is tolerant and records rejections instead of failing the whole batch.
- auctionhouse.fyi BookUpload: entries [itemKey, unitBuyoutCopper, stack, timeLeftBand, auctionCount],
  itemKey = itemId + 2^31 * variant. Source: auctionhouse.fyi/openapi.json.
- Generic CSV / JSON in our own documented format (docs/DATABASE.md §Import formats).
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from typing import Any

from ..models import ObservationIn, ParsedBatch, Rejection, TIME_LEFT_VALUES, unit_from_total

MAX_JSON_BYTES = 64 * 1024 * 1024     # busiest Blizzard houses are ~9 MB; leave headroom
MAX_CSV_ROWS = 2_000_000
AHFYI_VARIANT_BASE = 2_147_483_648    # 2^31
AHFYI_TIME_BANDS = {0: "UNKNOWN", 1: "SHORT", 2: "MEDIUM", 3: "LONG", 4: "VERY_LONG"}


class ParseError(ValueError):
    """The whole payload is unusable (not a per-row problem)."""


def _load_json(raw: bytes) -> Any:
    if len(raw) > MAX_JSON_BYTES:
        raise ParseError(f"payload too large ({len(raw)} bytes > {MAX_JSON_BYTES})")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ParseError(f"invalid JSON: {e}") from None


def _as_int(v: Any) -> int | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, str) and v.strip().lstrip("-").isdigit():
        return int(v.strip())
    raise ValueError(f"not an integer: {v!r}")


def _blizzard_variant(item: dict) -> str | None:
    """Canonical variant key (ingest/variants.py): bonus ids + item modifiers, without the per-auction ones."""
    from .variants import blizzard
    return blizzard(item.get("bonus_lists") or [], item.get("modifiers") or [])


def parse_blizzard_house(raw: bytes) -> ParsedBatch:
    """Parse a Blizzard Forever /auctions/{houseId} or /auctions/{houseId}/commodities response.
    A response with no 'auctions' key (observed for some empty houses) yields an empty,
    complete batch: 'no listings' is data, not an error."""
    doc = _load_json(raw)
    if not isinstance(doc, dict):
        raise ParseError("expected a JSON object")
    out = ParsedBatch()
    append = out.observations.append
    # hot path (~250k auctions per big house): plain ints skip _as_int, items without bonus lists or
    # modifiers skip _blizzard_variant; anything else goes the careful way, same results
    def num(v):
        return v if type(v) is int else _as_int(v)
    for i, a in enumerate(doc.get("auctions") or []):
        ref = f"row{i}"
        try:
            aid = num(a.get("id"))
            item = a.get("item") or {}
            item_id = num(item.get("id"))
            qty = num(a.get("quantity"))
            if aid is None or item_id is None or qty is None:
                raise ValueError("missing id, item.id or quantity")
            ref = f"a{aid}"
            unit = num(a.get("unit_price"))
            buyout = num(a.get("buyout"))
            total = None
            if unit is None and buyout is not None and buyout <= 0:
                unit = 0 if qty > 0 else None             # rejected as before (no positive price)
            elif unit is None and buyout is not None:
                # per-unit price from the stack buyout: a stack that doesn't divide evenly is floored to whole
                # copper (at least 1c; data-repo/fetch.py floors too, so both stay in parity) and the exact
                # total is kept in stack_buyout (GI-065). A non-positive quantity gives no unit price (GB-191).
                unit = unit_from_total(buyout, qty) if qty > 0 else None
                total = buyout if unit is not None else None
            tl = str(a.get("time_left") or "UNKNOWN").upper()
            append(ObservationIn(
                item_id=item_id, quantity=qty, unit_buyout=unit, auction_ref=f"bz:{aid}", buyout_total=total,
                variant=_blizzard_variant(item) if ("bonus_lists" in item or "modifiers" in item) else None,
                bid=num(a.get("bid")),
                time_left=tl if tl in TIME_LEFT_VALUES else "UNKNOWN",
            ))
        except (ValueError, TypeError, AttributeError) as e:
            out.rejections.append(Rejection(ref, f"malformed auction: {e}"))
    return out


def decode_ahfyi_item_key(key: int) -> tuple[int, str | None]:
    variant, item_id = divmod(int(key), AHFYI_VARIANT_BASE)
    if item_id == 0:
        raise ValueError("itemId must be nonzero")
    return item_id, (f"fyi:{variant}" if variant else None)


def parse_ahfyi_book(raw: bytes) -> ParsedBatch:
    """Parse an auctionhouse.fyi BookUpload document (the format its addon/app produce).
    Identical entry tuples are merged (auctionCount summed) so dedup stays exact."""
    doc = _load_json(raw)
    if not isinstance(doc, dict) or "entries" not in doc:
        raise ParseError("not a BookUpload document (missing 'entries')")
    out = ParsedBatch(observed_at=_as_int(doc.get("at")), complete=bool(doc.get("complete", False)))
    merged: dict[tuple, int] = {}
    for i, e in enumerate(doc["entries"]):
        try:
            if not isinstance(e, list) or len(e) != 5:
                raise ValueError("entry must have 5 fields")
            key, unit, stack, band, count = (_as_int(x) for x in e)
            if key is None or stack is None or count is None:
                raise ValueError("null key/stack/count")
            decode_ahfyi_item_key(key)
            sig = (key, unit, stack, band or 0)
            merged[sig] = merged.get(sig, 0) + count
        except (ValueError, TypeError) as ex:
            out.rejections.append(Rejection(f"entry{i}", str(ex)))
    for (key, unit, stack, band), count in merged.items():
        item_id, variant = decode_ahfyi_item_key(key)
        out.observations.append(ObservationIn(
            item_id=item_id, variant=variant, quantity=stack * count if stack > 0 else stack,
            unit_buyout=unit, auction_ref=f"fyi:{key}:{unit}:{stack}:{band}",
            time_left=AHFYI_TIME_BANDS.get(band, "UNKNOWN"), listing_count=count,
        ))
    return out


CSV_REQUIRED = {"item_id", "quantity", "unit_buyout"}


def parse_csv(raw: bytes) -> ParsedBatch:
    """Our CSV import format. Required columns: item_id, quantity, unit_buyout (copper or '1g 2s').
    Optional: variant, item_level, bid, time_left, auction_ref, listing_count."""
    from ..money import parse_money
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ParseError("CSV must be UTF-8") from None
    reader = csv.DictReader(io.StringIO(text))
    cols = {c.strip() for c in (reader.fieldnames or [])}
    missing = CSV_REQUIRED - cols
    if missing:
        raise ParseError(f"CSV missing columns: {sorted(missing)}")
    out = ParsedBatch()
    for i, row in enumerate(reader, start=2):
        if i > MAX_CSV_ROWS:
            raise ParseError("too many CSV rows")
        row = {k.strip(): (v.strip() if isinstance(v, str) else v) for k, v in row.items() if k}
        try:
            item_id = _as_int(row["item_id"])
            qty = _as_int(row["quantity"])
            unit = parse_money(row["unit_buyout"]) if row.get("unit_buyout") else None
            if item_id is None or qty is None:
                raise ValueError("item_id and quantity required")
            ref = row.get("auction_ref") or _entry_hash("csv", item_id, row.get("variant"), unit, qty, i)
            out.observations.append(ObservationIn(
                item_id=item_id, quantity=qty, unit_buyout=unit, auction_ref=ref,
                variant=row.get("variant") or None,
                item_level=_as_int(row.get("item_level") or None),
                bid=parse_money(row["bid"]) if row.get("bid") else None,
                time_left=(row.get("time_left") or "UNKNOWN").upper(),
                listing_count=_as_int(row.get("listing_count") or None) or 1,
            ))
        except (ValueError, TypeError) as e:
            out.rejections.append(Rejection(f"line{i}", str(e)))
    return out


def parse_json_observations(raw: bytes) -> ParsedBatch:
    """Our JSON import format: {"observed_at": ms?, "complete": bool?, "observations": [ {...CSV fields} ]}."""
    doc = _load_json(raw)
    if not isinstance(doc, dict) or not isinstance(doc.get("observations"), list):
        raise ParseError("expected {'observations': [...]}")
    out = ParsedBatch(observed_at=_as_int(doc.get("observed_at")), complete=bool(doc.get("complete", True)))
    for i, r in enumerate(doc["observations"]):
        try:
            if not isinstance(r, dict):
                raise ValueError("observation must be an object")
            item_id, qty = _as_int(r.get("item_id")), _as_int(r.get("quantity"))
            if item_id is None or qty is None:
                raise ValueError("item_id and quantity required")
            unit = _as_int(r.get("unit_buyout"))
            total = _as_int(r.get("stack_buyout"))         # the exact stack total, when the source has one (GI-065)
            if unit is None and total is not None:
                unit = unit_from_total(total, qty)
            out.observations.append(ObservationIn(
                item_id=item_id, quantity=qty, unit_buyout=unit, buyout_total=total if unit is not None else None,
                auction_ref=str(r.get("auction_ref") or _entry_hash("json", item_id, r.get("variant"), unit, qty, i)),
                variant=r.get("variant") or None, item_level=_as_int(r.get("item_level")),
                bid=_as_int(r.get("bid")), time_left=str(r.get("time_left") or "UNKNOWN").upper(),
                listing_count=_as_int(r.get("listing_count")) or 1,
            ))
        except (ValueError, TypeError) as e:
            out.rejections.append(Rejection(f"obs{i}", str(e)))
    return out


def _entry_hash(*parts: Any) -> str:
    return "h:" + hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:24]
