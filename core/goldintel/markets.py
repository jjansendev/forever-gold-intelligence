"""Market identity.

Canonical id: forever.{region}.{ruleset}.{faction}. Sources disagree on what a market is
(Blizzard exposes house ids; auctionhouse.fyi uses ruleset x faction), and the Blizzard
house-id -> ruleset/faction mapping is UNVERIFIED (see RISKS.md R2). Unverified identities
are stored as *provisional* markets and are never merged silently.
"""
from __future__ import annotations

from dataclasses import dataclass

REGIONS = {"us", "eu", "kr", "tw", "cn"}
RULESETS = {"normal", "pvp", "rp", "rppvp"}
FACTIONS = {"alliance", "horde", "neutral"}


@dataclass(frozen=True)
class Market:
    market_id: str
    region: str
    ruleset: str | None
    faction: str | None
    house_type: str            # faction | neutral | unknown
    provisional: bool = False
    note: str | None = None


def canonical_market(region: str, ruleset: str, faction: str) -> Market:
    region, ruleset, faction = region.lower(), ruleset.lower(), faction.lower()
    if region not in REGIONS:
        raise ValueError(f"unknown region {region!r}")
    if ruleset not in RULESETS:
        raise ValueError(f"unknown ruleset {ruleset!r}")
    if faction not in FACTIONS:
        raise ValueError(f"unknown faction {faction!r}")
    return Market(
        market_id=f"forever.{region}.{ruleset}.{faction}",
        region=region, ruleset=ruleset, faction=faction,
        house_type="neutral" if faction == "neutral" else "faction",
    )


def provisional_blizzard_house(region: str, house_id: int, house_name: str | None = None) -> Market:
    """A Blizzard house whose ruleset is not yet verified. Faction inferred only from the
    house *name* Blizzard returns (Alliance/Horde/Blackwater), never guessed from the id."""
    region = region.lower()
    if region not in REGIONS:
        raise ValueError(f"unknown region {region!r}")
    faction, house_type = None, "unknown"
    name = (house_name or "").lower()
    if "alliance" in name:
        faction, house_type = "alliance", "faction"
    elif "horde" in name:
        faction, house_type = "horde", "faction"
    elif "blackwater" in name:
        faction, house_type = "neutral", "neutral"
    return Market(
        market_id=f"forever.{region}.house-{int(house_id)}",
        region=region, ruleset=None, faction=faction, house_type=house_type,
        provisional=True, note=f"Blizzard house {house_id} {house_name or ''}".strip(),
    )


def parse_ahfyi_market(external_id: str) -> Market:
    """auctionhouse.fyi ids look like 'forever.normal.alliance.us'."""
    parts = external_id.split(".")
    if len(parts) != 4 or parts[0] != "forever":
        raise ValueError(f"unrecognised auctionhouse.fyi market {external_id!r}")
    _, ruleset, faction, region = parts
    return canonical_market(region, ruleset, faction)
