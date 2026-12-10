"""Realised farming income: what your recorded farming sessions actually brought in (GI-096).

The session GPH in engine.py values the loot at today's market price, assuming it all sells. This
module says what did sell, from your own records only:

- coin looted in the session (observed by the addon);
- AH sales of the items you looted, from the auction mail the addon reads (auction_mail, kind
  'sale': the money attached, i.e. after the AH cut);
- vendor money the farming character took during the session, up to the vendor value of the
  session's units that are otherwise unaccounted for (vendor sales are totals, not itemised);
- minus the session's recorded consumables.

The matching itself (which sale belongs to which session, what was bought, crafted or already held,
transfers between your characters, the confidence and the figures to show) is attribution.py; the
design is docs/REALIZED_GPH.md. This module keeps the GI-096 entry points and their keys.
"""
from __future__ import annotations

from ..db.repository import SQLiteRepository

HOUR_MS = 3_600_000

BASIS = ("coin looted + AH sales of the looted items (auction mail, after the AH cut), matched oldest units "
         "first against the units you farmed, bought, crafted or already held (the selling character's own units "
         "first; sales within 60 days of the session), + vendor money taken during the session (a total, not "
         "itemised: capped at the vendor value of the session's unaccounted units), − consumables.")


def _sale_net(r) -> int | None:
    """What the sale earned: gross - cut. The sale mail's money also carries the refunded deposit, which was
    your own gold paid at posting: it is never income (GB-029, decision 6). The flip and craft trackers'
    rule (flipping/tracker._proceeds)."""
    from .attribution import _sale_net as net
    return net(r)


def realized_by_session(repo: SQLiteRepository, session_ids: list[int] | None = None, *,
                        unit_values: dict[int, int] | None = None, detail: bool = False) -> dict[int, dict]:
    """{session_id: {...}} for every ended session (or the ones given): looted units, units sold,
    realised AH proceeds, realised total and realised GPH, plus (attribution.py) where the rest of the
    loot went, the match confidence and the figures to show (`gph_realised_so_far`, `gph_realised_projected`).

    unit_values {item_id: copper} weighs the confidence by value instead of by units. detail=True adds each
    session's attributed sales (`sales`: mail id, units, proceeds, rule) and vendor transactions."""
    from .attribution import attribute
    res = attribute(repo, unit_values=unit_values)
    out = res["sessions"]
    if session_ids is not None:
        keep = set(session_ids)
        out = {k: v for k, v in out.items() if k in keep}
    if detail:
        for o in out.values():
            o["sales"] = []
        for a in res["allocations"]:
            if a["session_id"] in out:
                out[a["session_id"]]["sales"].append(a)
    else:
        for o in out.values():
            o.pop("vendor_tx", None)
    return out


def by_zone(sessions: list[dict], realized: dict[int, dict]) -> dict[str, dict]:
    """Pooled realised GPH per zone: total realised income / total hours (not a median: a session
    whose loot hasn't sold yet pulls it down, which is what happened).

    Only sessions whose own realised figure is shown are pooled: the same attribution and confidence rule
    as a session row (attribution._finish: `gph_realised_so_far` is None when the match confidence is low or
    no sale mail exists). A zone with no such session gets no number (`realized_gph` None) and the sessions'
    own note instead, so the Rankings and the Recorded sessions tables never disagree (UI review H2).
    `realised_sessions` / `sessions_with_hours` say how many sessions the figure covers."""
    acc: dict[str, dict] = {}
    for s in sessions:
        r = realized.get(s["session_id"])
        if not r or not r["hours"]:
            continue                                  # no duration: nothing per hour to pool
        z = acc.setdefault(s.get("zone") or "unknown", {"hours": 0.0, "total": 0, "looted": 0, "sold": 0,
                                                        "n": 0, "shown": 0, "notes": []})
        z["n"] += 1
        if r.get("gph_realised_so_far") is None:      # low confidence / no sale mail: no number for it
            z["notes"].append(r.get("realised_note") or "no realised figure")
            continue
        z["shown"] += 1
        z["hours"] += r["hours"]
        z["total"] += r["realized_total"]
        z["looted"] += r["units_looted"]
        z["sold"] += r["units_sold"]
    out: dict[str, dict] = {}
    for k, v in acc.items():
        if not v["shown"]:
            notes = sorted(set(v["notes"]))
            out[k] = {"realized_gph": None, "sold_share": None, "realised_status": "none",
                      "realised_note": notes[0] if len(notes) == 1 else
                      "no session here has enough matched sales for a realised figure yet",
                      "realised_sessions": 0, "sessions_with_hours": v["n"]}
            continue
        out[k] = {"realized_gph": round(v["total"] / v["hours"]) if v["hours"] > 0 else None,
                  "sold_share": round(v["sold"] / v["looted"], 3) if v["looted"] else None,
                  "realised_status": "ok" if v["shown"] == v["n"] else "partial",
                  "realised_note": None if v["shown"] == v["n"] else
                  f"from {v['shown']} of {v['n']} sessions: the others have too few matched sales for a figure",
                  "realised_sessions": v["shown"], "sessions_with_hours": v["n"]}
    return out
