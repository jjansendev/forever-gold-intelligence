"""The cart's save protocol between the dashboard page, the app and the game (GB-004, decision 2).

The page used to post its whole list and the app deleted (and tombstoned, GI-068) every line the list
didn't hold. A page whose cart load had failed (empty list), or that was opened before the game's save
added a line, so deleted lines it had never seen, here and in game.

Now a save names what the page loaded:
  seen      the line keys the page holds from the app (its last load or save answer). Only these can be
            deleted by leaving them out of `items`; a line the page never saw is always kept.
  edited    (optional) the keys of the lines the page changed or added since then. A line that was seen
            and not edited keeps the app's copy: a quantity the game changed meanwhile (GB-025) is not
            undone by an open page. Without it, every posted line counts as edited (the page's copy wins).
  base_rev  the cart revision the page's copy is from (cart.rev, bumped by every change here and by
            the importer). A stale base is reported (`stale`) so the page takes the app's list.
  remove    explicit deletions (any client).
An old client that sends no `seen` gets merge semantics: its lines are added or updated, nothing is
deleted except `remove`.

A line the page saw that is no longer in the app (deleted in another browser or bought out in game)
is not brought back by a page that still holds it: it is reported in `gone_elsewhere`.
"""
from __future__ import annotations

REV_SETTING = "cart.rev"
# fields only the app writes on a line: what the game said last about an in-game line (importer.py,
# GB-025) and where it came from. A page's save of that line keeps them.
SERVER_FIELDS = ("src", "gq", "gmax", "gt")


def _keys(v, limit: int = 500) -> set[str] | None:
    if not isinstance(v, list):
        return None
    return {str(k)[:24] for k in v[:limit] if isinstance(k, (str, int)) and not isinstance(k, bool) and str(k)}


def parse_protocol(b: dict) -> dict:
    """The protocol fields of a POST /api/cart body, validated (None where absent)."""
    rev = b.get("base_rev")
    base = int(rev) if isinstance(rev, int) and not isinstance(rev, bool) and rev >= 0 else None
    return {"seen": _keys(b.get("seen")), "edited": _keys(b.get("edited")),
            "remove": _keys(b.get("remove")) or set(), "base_rev": base}


def current_rev(repo) -> int:
    try:
        return int(repo.get_setting(REV_SETTING) or 0)
    except (TypeError, ValueError):
        return 0


def merge(prev: list[dict], items: list[dict], proto: dict, rev: int, cap: int) -> dict:
    """The cart after a page's save. prev: the app's cart now; items: the page's valid lines.
    Returns {cart, deleted (keys), gone_elsewhere (keys), full (keys not stored: cart full), changed}."""
    seen, edited, remove = proto["seen"], proto["edited"], proto["remove"]
    sent = {it["k"]: it for it in items}
    have = {c.get("k") for c in prev}
    deleted = set(remove)
    if seen is not None:
        deleted |= seen - set(sent)
    deleted &= have
    new_rev = rev + 1
    out: list[dict] = []
    changed = bool(deleted)
    for c in prev:
        k = c.get("k")
        if k in deleted:
            continue
        it = sent.get(k)
        if it is None or (edited is not None and k not in edited):
            out.append(c)                    # not on the page, or the page didn't touch it: the app's copy
            continue
        line = {**it, **{f: c[f] for f in SERVER_FIELDS if f in c}, "u": new_rev}
        if {kk: v for kk, v in line.items() if kk != "u"} != {kk: v for kk, v in c.items() if kk != "u"}:
            changed = True
            out.append(line)
        else:
            out.append(c)
    gone, full = [], []
    for it in items:
        k = it["k"]
        if k in have or k in deleted:
            continue
        if seen is not None and k in seen:
            gone.append(k)                    # the page had it from the app; it's gone here since: not re-added
            continue
        if len(out) >= cap:
            full.append(k)
            continue
        out.append({**it, "u": new_rev})
        changed = True
    return {"cart": out, "deleted": sorted(deleted), "gone_elsewhere": gone, "full": full, "changed": changed,
            "rev": new_rev if changed else rev}
