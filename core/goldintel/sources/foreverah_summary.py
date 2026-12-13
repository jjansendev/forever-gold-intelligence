"""Forever AH's market list as an ingest payload (format foreverah-summary-1) and its parser (ingest
PARSERS['foreverah']). Its own module, importing no source module, so the ingest service can load it without an import
cycle (sources/forever_ah.py explains the mode)."""
from __future__ import annotations

from typing import Any  # noqa: F401


def summary_doc(rows: list[dict]) -> tuple[bytes, dict]:
    """The market list's rows -> our compact document for the import: [item, lowest, p10, median, units, auctions].
    A row without a lowest price, units or auctions has nothing buyable: no row (unknown, never zero)."""
    import json as _json
    out, rep = [], {"rows": len(rows), "kept": 0, "no_buyout": 0}
    for r in rows:
        lo, qty, n = r.get("min_unit"), r.get("quantity"), r.get("listings")
        if not lo or not qty or not n:
            rep["no_buyout"] += 1
            continue
        out.append([r["item_id"], lo, r.get("p10_unit"), r.get("median_unit"), qty, min(n, qty)])
    rep["kept"] = len(out)
    return _json.dumps({"format": "foreverah-summary-1", "rows": out}, separators=(",", ":")).encode(), rep


def parse_summary(raw: bytes):
    """ingest PARSERS['foreverah']: our document -> observations (umbral_market.summary_book per item)."""
    import json as _json

    from ..ingest.parsers import ParseError as IngestParseError
    from ..models import ObservationIn, ParsedBatch, Rejection
    from .umbral_market import summary_book
    try:
        doc = _json.loads(raw)
    except (ValueError, UnicodeDecodeError) as e:
        raise IngestParseError(f"forever ah summary: not JSON ({e})") from e
    if not isinstance(doc, dict) or doc.get("format") != "foreverah-summary-1" or not isinstance(doc.get("rows"), list):
        raise IngestParseError("forever ah summary: not a foreverah-summary-1 document")
    out = ParsedBatch(complete=True)
    for i, r in enumerate(doc["rows"]):
        try:
            iid, lo, p10, med, qty, n = r
            book = summary_book(int(lo), None if p10 is None else int(p10), None if med is None else int(med),
                                int(qty), int(n))
            if not book:
                raise ValueError("lowest, 10th percentile, units and auctions contradict each other")
        except (ValueError, TypeError) as e:
            out.rejections.append(Rejection(f"row{i}", str(e)))
            continue
        for units, unit, auctions, band in book:
            out.observations.append(ObservationIn(item_id=int(iid), quantity=units, unit_buyout=unit,
                                                  auction_ref=f"fah:{iid}:{band}", listing_count=auctions))
    return out
