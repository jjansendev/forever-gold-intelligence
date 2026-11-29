"""Auction durations: the ONE table of duration codes <-> listing hours (GI-015).

The client posts with a duration code (C_AuctionHouse.PostItem / PostCommodity: 1, 2 or 3). What
those codes mean in hours on WoW: Forever is not settled in this code base: the lifecycle classifier,
the user guide and a public guide say Forever's auctions last 2, 8 or 24 h, while the retail client
family the game runs on uses 12, 24 and 48 h. Until the client says (in-client checklist C-01) the
table below is ASSUMED and every caller labels it so.

Where the hours come from, best first:
  configured  the user set them (setting "ah.durations": {"1": h, "2": h, "3": h})
  client      the addon saw them in game (GoldIntelDB.durations, imported as setting
              "ah.durations.client"): the seconds left on your own auction right after you posted it
              ("owned"), or the post frame's duration labels ("label"). "owned" wins over "label".
  assumed     ASSUMED_HOURS below (the evidence the audit found: 2 / 8 / 24 h)

Deposits are stored by duration code (and the hours believed at the time, for provenance), so a
corrected table never mislabels what was learned. The expiry model uses the hours of the duration
you post with (posting rules' `dur`, default code 2).
"""
from __future__ import annotations

import math

CODES = (1, 2, 3)
ASSUMED_HOURS: dict[int, int] = {1: 2, 2: 8, 3: 24}
# what deposits.py and posting.py used to call the codes (before GI-015): only for migrating old rows
LEGACY_HOURS: dict[int, int] = {1: 12, 2: 24, 3: 48}
DEFAULT_CODE = 2                       # posting rules' default `dur`
SETTING = "ah.durations"               # user-configured hours per code
CLIENT_SETTING = "ah.durations.client"  # what the addon recorded in game
CLIENT_SOURCES = ("owned", "label")    # preference
MIN_H, MAX_H = 1, 168                  # a plausible listing length


def _clean(raw) -> dict[int, int] | None:
    """{code: hours} for codes 1..3 with plausible whole hours, or None when it isn't a full, increasing table."""
    if not isinstance(raw, dict):
        return None
    out: dict[int, int] = {}
    for c in CODES:
        v = raw.get(c, raw.get(str(c)))
        if isinstance(v, dict):
            v = v.get("h")
        try:
            h = int(round(float(v)))
        except (TypeError, ValueError):
            return None
        if not MIN_H <= h <= MAX_H:
            return None
        out[c] = h
    if not out[1] < out[2] < out[3]:
        return None
    return out


def _client_hours(rec) -> tuple[dict[int, int] | None, str | None]:
    """The client record -> the best full table and its source ("owned" first; per code)."""
    if not isinstance(rec, dict):
        return None, None
    codes = rec.get("codes") if isinstance(rec.get("codes"), dict) else rec
    best: dict = {}
    srcs = set()
    for c in CODES:
        e = codes.get(c, codes.get(str(c))) if isinstance(codes, dict) else None
        if not isinstance(e, dict):
            continue
        for s in CLIENT_SOURCES:
            if isinstance(e.get(s), (int, float)):
                if (s == "owned" and isinstance(e.get("label"), (int, float))
                        and int(round(e["owned"])) != int(round(e["label"])) and (e.get("owned_n") or 1) < 2):
                    # GB-034 (app side): one owned-auction reading that contradicts the post frame's label may
                    # have measured an older auction; the label stands until a second sample agrees
                    continue
                best[c] = e[s]
                srcs.add(s)
                break
    how = "owned" if srcs == {"owned"} else "label" if srcs == {"label"} else "owned+label"
    t = _clean(best)
    if t is not None:
        return t, how
    # only some codes seen: enough when they single out one of the two known tables
    seen = {c: int(round(v)) for c, v in best.items() if isinstance(v, (int, float))}
    if seen:
        fits = [cand for cand in (ASSUMED_HOURS, LEGACY_HOURS) if all(cand[c] == h for c, h in seen.items())]
        if len(fits) == 1:
            return dict(fits[0]), how + " for code " + ",".join(str(c) for c in sorted(seen))
    return None, None


def table(repo=None) -> dict:
    """{"hours": {code: h}, "source": configured|client|assumed, "verified": bool, "label": str}."""
    if repo is not None:
        try:
            cfg = _clean(repo.get_setting(SETTING))
        except Exception:  # noqa: BLE001 - no settings table: the assumption
            cfg = None
        if cfg:
            return {"hours": cfg, "source": "configured", "verified": False,
                    "label": "set in Settings (" + "/".join(str(cfg[c]) for c in CODES) + " h)"}
        try:
            cl, how = _client_hours(repo.get_setting(CLIENT_SETTING))
        except Exception:  # noqa: BLE001
            cl, how = None, None
        if cl:
            return {"hours": cl, "source": "client", "verified": True,
                    "label": f"seen in game ({how}: " + "/".join(str(cl[c]) for c in CODES) + " h)"}
    return {"hours": dict(ASSUMED_HOURS), "source": "assumed", "verified": False,
            "label": "assumed " + "/".join(str(ASSUMED_HOURS[c]) for c in CODES)
                     + " h (not yet confirmed in game: open the AH and post once with the addon)"}


def hours(code: int | None = None, repo=None, tab: dict | None = None) -> int:
    """Listing hours of a duration code (default: the posting default)."""
    t = (tab or table(repo))["hours"]
    c = DEFAULT_CODE if code is None else int(code)
    if c not in t:
        raise ValueError(f"unknown auction duration code {code!r} (1, 2 or 3)")
    return t[c]


def code_for_hours(h: float, tab: dict | None = None) -> int | None:
    """The code whose hours match `h` exactly, else None."""
    for c, v in (tab or table())["hours"].items():
        if v == h:
            return c
    return None


def describe(code: int | None = None, repo=None, tab: dict | None = None) -> str:
    """'8 h (assumed)' / '24 h' for labels."""
    t = tab or table(repo)
    h = hours(code, tab=t)
    return f"{h} h" + ("" if t["verified"] or t["source"] == "configured" else " (assumed)")


def load_rules(repo):
    """Posting rules (for code_for_item), or None when they can't be read."""
    try:
        from .. import posting
        return posting.load(repo)
    except Exception:  # noqa: BLE001 - no rules: the default
        return None


def code_for_item(rules, item_id: int | None = None) -> int:
    """The duration code the posting rules post the item with (item rule > default; DEFAULT_CODE)."""
    try:
        r = dict(rules["default"])
        if item_id is not None:
            r.update(rules["items"].get(str(item_id), {}))
        c = int(r.get("dur") or DEFAULT_CODE)
        return c if c in CODES else DEFAULT_CODE
    except Exception:  # noqa: BLE001 - no or odd rules: the default
        return DEFAULT_CODE


def posting_code(repo, item_id: int | None = None) -> int:
    """The duration code your posting rules post the item with (default DEFAULT_CODE)."""
    return code_for_item(load_rules(repo), item_id)


def for_addon(repo) -> dict:
    """GoldIntelData.durations: {h = {[1]=..,[2]=..,[3]=..}, src = configured|client|assumed}."""
    t = table(repo)
    return {"h": {c: t["hours"][c] for c in CODES}, "src": t["source"]}


MAX_SAMPLES = 10                       # owned-auction readings kept per code (newest)


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _resolve_owned(rec: dict, prev_owned, prev_t, new_h: int | None, t: int | None) -> None:
    """The owned-auction readings of one code, by the addon's time `t` (GB-034). Each distinct t is one
    sample ([t, hours, weight, superseded]); the same save imported twice is not a new sample. The
    newest reading is the code's `owned`; `owned_n` counts the agreeing samples not superseded. A stored
    reading that contradicts at least 2 newer readings which agree with each other is marked superseded
    (kept, never counted again): an old wrong reading in the app's DB no longer outvotes the client, and
    an older save (another account, a restored WTF) imported later no longer replaces a newer reading."""
    raw = rec.get("samples")
    samples = [list(x) for x in raw if isinstance(x, list) and len(x) >= 2 and _num(x[0]) and _num(x[1])] \
        if isinstance(raw, list) else []
    if not samples and isinstance(prev_owned, (int, float)):        # a record from before samples were kept
        samples = [[int(prev_t) if _num(prev_t) else 0, int(prev_owned), max(1, int(rec.get("owned_n") or 1)), 0]]
    for x in samples:
        x[:] = [int(x[0]), int(x[1]), int(x[2]) if len(x) > 2 and _num(x[2]) else 1, 1 if len(x) > 3 and x[3] else 0]
    if new_h is not None:
        st = t if t is not None else 0
        same = next((x for x in samples if x[0] == st), None)
        if same is None:
            samples.append([st, new_h, 1, 0])
        elif same[1] != new_h:
            same[1], same[2], same[3] = new_h, 1, 0
    samples.sort(key=lambda x: x[0])
    live = [x for x in samples if not x[3]]
    if live:
        newest = live[-1][1]
        lead = 0
        for x in reversed(live):
            if x[1] != newest:
                break
            lead += 1
        if lead >= 2:                     # two or more newest readings agree: older contradicting ones go
            for x in live[:-lead]:
                if x[1] != newest:
                    x[3] = 1
        rec["owned"] = newest
        rec["owned_n"] = sum(x[2] for x in samples if not x[3] and x[1] == newest) if lead >= 2 else \
            (live[-1][2] if lead == 1 else 1)
        sup = [x for x in samples if x[3]]
        if sup:
            rec["superseded"] = sorted({x[1] for x in sup})
    rec["samples"] = samples[-MAX_SAMPLES:]


def import_saved(repo, raw, now_ms: int | None = None) -> int:
    """GoldIntelDB.durations (addon) -> setting CLIENT_SETTING. Shape:
        { [code] = { owned = hours, label = hours, t = seconds } }
    Values are validated (1..168 h, codes 1..3); anything else is ignored. Returns codes stored."""
    if isinstance(raw, list):                    # a Lua array {[1]=..,[2]=..} may come back as a list
        raw = {i + 1: v for i, v in enumerate(raw)}
    if not isinstance(raw, dict):
        return 0
    cur = repo.get_setting(CLIENT_SETTING) or {}
    codes = dict(cur.get("codes") or {}) if isinstance(cur, dict) else {}
    n = 0
    for c in CODES:
        e = raw.get(c, raw.get(str(c)))
        if not isinstance(e, dict):
            continue
        rec = dict(codes.get(str(c)) or {})
        prev_owned, prev_t = rec.get("owned"), rec.get("t")
        t = e.get("t")
        t = int(t) if isinstance(t, (int, float)) and not isinstance(t, bool) and math.isfinite(t) else None
        for s in CLIENT_SOURCES:
            v = e.get(s)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                continue
            h = int(round(v))
            if MIN_H <= h <= MAX_H:
                rec[s] = h
        if rec:
            if "owned" in rec:
                _resolve_owned(rec, prev_owned, prev_t, rec["owned"] if _num(e.get("owned")) else None, t)
            if t is not None:
                rec["t"] = max(t, prev_t) if isinstance(prev_t, int) else t
            codes[str(c)] = rec
            n += 1
    if n:
        repo.set_setting(CLIENT_SETTING, {"codes": codes, "imported_at": now_ms})
    return n
