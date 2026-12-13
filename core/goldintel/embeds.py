"""Shareable price cards: one item's price at one house as text you can paste (Discord, a forum, a note), as Markdown,
and as a small JSON payload for a widget. Every form carries:
  * where the numbers come from, as a credit line with the source's link (Umbral Market's terms ask for "Data by
    Umbral Market" linked to https://umbralmarket.com/forever and item names linked to its item page; Forever AH and
    Blizzard's Battle.net API are credited when theirs are used);
  * when they were observed and how old they are, and a "stale" mark past 3 hours;
  * which numbers are observed and which are calculated.
One item, one house, made when you ask: a card to share, not a price feed. Nothing is published by Gold Intel;
copying the card is your action.
"""
from __future__ import annotations

from typing import Any

from .money import format_copper

STALE_MS = 3 * 3_600_000
BLIZZARD_CREDIT = {"text": "Source data: Blizzard Battle.net API", "url": "https://develop.battle.net/"}


class NotFound(ValueError):
    pass


def _age_words(ms: int | None) -> str:
    if ms is None:
        return "age unknown"
    m = ms // 60_000
    if m < 1:
        return "just now"
    if m < 90:
        return f"{m} min ago"
    h = m // 60
    return f"{h} h ago" if h < 48 else f"{h // 24} days ago"


RULESETS = {"pvp": "PvP", "normal": "Normal", "rp": "RP", "rppvp": "RP-PvP"}


def house_label(repo: Any, market_id: str) -> str:
    """'US Normal · Horde', 'US Normal · Neutral', or the id when the house isn't described (like the dashboard)."""
    mk = repo.get_market(market_id)
    region, ruleset, faction = (getattr(mk, "region", None), getattr(mk, "ruleset", None), getattr(mk, "faction", None))
    if not region or not faction:
        return market_id
    return f"{region.upper()} {RULESETS.get(ruleset or '', ruleset or '')} · {faction.capitalize()}".replace("  ", " ")


def item_card(svc: Any, market_id: str, item_key: str, now: int) -> dict:
    """{json, text, markdown} for one item at one house. Umbral Market's row is used when one is held for this house
    (it is then the price source); otherwise Gold Intel's own analysis of the house's snapshots."""
    from .sources.external_read import CREDITS
    repo = svc.repo
    iid = int(str(item_key).split("|")[0]) if str(item_key).split("|")[0].isdigit() else None
    if iid is None:
        raise NotFound("item must be an item id")
    name = (repo.items([iid]).get(iid) or {}).get("name")
    umb = repo.one("SELECT * FROM umbral_item WHERE market_id=? AND item_id=? AND bkey='' AND sfx=''", (market_id, iid))
    credits: list[dict] = []
    if umb is not None and "|" not in str(item_key):
        name = name or umb["name"]
        observed_at = umb["scanned_at"]
        prices = {"lowest": umb["minp"], "market_value": umb["mkt"], "median": umb["med"], "units": umb["qty"],
                  "auctions": umb["n"], "change_24h_pct": umb["chg24"]}
        natures = {"observed": ["lowest", "units", "auctions"], "calculated": ["market_value", "median", "change_24h_pct"]}
        basis = "Umbral Market's hourly scan; market value = average of the cheapest 15% of units (Umbral Market)"
        credits.append(dict(CREDITS["umbral"]))
        item_url = f"https://umbralmarket.com/forever/item/{iid}"
    else:
        from .market.analysis import analyse_item
        a = analyse_item(repo, svc.h, market_id, str(item_key), now, name)
        if a.observed_at is None and a.market_value is None:
            raise NotFound("no price for this item at this house yet")
        name = name or a.name
        observed_at = a.observed_at
        prices = {"lowest": a.current_min, "market_value": a.market_value, "median": a.current_median,
                  "units": a.units, "auctions": a.listings, "median_30d": a.hist_median_30d}
        natures = {"observed": ["lowest", "units", "auctions"], "calculated": ["market_value", "median", "median_30d"]}
        basis = "Gold Intel's analysis of the house's snapshots; market value is floor-weighted with outliers removed"
        credits.append(dict(BLIZZARD_CREDIT))
        item_url = None
    age_ms = None if not observed_at else max(0, now - observed_at)
    stale = age_ms is None or age_ms > STALE_MS
    house = house_label(repo, market_id)
    payload = {"item_id": iid, "item_key": str(item_key), "name": name, "market_id": market_id, "house": house,
               "prices_copper": prices, "observed_at": observed_at, "age_ms": age_ms, "stale": stale,
               "natures": natures, "basis": basis, "credits": credits, "item_url": item_url,
               "note": "a snapshot of the auction house when observed, not a promise of what it will sell for"}
    shown = [(k, v) for k, v in (("Lowest", prices.get("lowest")), ("Market value", prices.get("market_value")),
                                 ("Median", prices.get("median"))) if v]
    nm = name or f"Item {iid}"
    line = " · ".join(f"{k} {format_copper(v)}" for k, v in shown) or "no price"
    units = f" · {prices['units']:,} listed" if prices.get("units") is not None else ""
    when = _age_words(age_ms) + (" (stale: check in game)" if stale else "")
    credit_txt = " · ".join(c["text"] for c in credits)
    text = (f"{nm} at {house}: {line}{units}\n"
            f"Observed {when}. {credit_txt}" + "".join(f" <{c['url']}>" for c in credits)
            + (f"\n{item_url}" if item_url else ""))
    md_name = f"[{nm}]({item_url})" if item_url else f"**{nm}**"
    markdown = (f"{md_name} at {house}: {line}{units}  \n"
                f"*Observed {when}.* " + " · ".join(f"[{c['text']}]({c['url']})" for c in credits))
    return {"json": payload, "text": text, "markdown": markdown}
