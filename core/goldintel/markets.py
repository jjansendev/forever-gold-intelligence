"""Market identity.

Canonical id: forever.{region}.{ruleset}.{faction}. With per-realm markets switched on (setting
PER_REALM_SETTING, default off until the client confirms each realm has its own auction houses:
in-client check C-22), the addon's own data is filed under forever.{region}.{ruleset}.r-{realm}.{faction}
(the faction stays the last part, so code reading the house from the id keeps working). Sources disagree on what a market is
(Blizzard exposes house ids; auctionhouse.fyi uses ruleset x faction), and the Blizzard
house-id -> ruleset/faction mapping is UNVERIFIED (see RISKS.md R2). Unverified identities
are stored as *provisional* markets and are never merged silently.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

REGIONS = {"us", "eu", "kr", "tw", "cn"}
RULESETS = {"normal", "pvp", "rp", "rppvp"}
FACTIONS = {"alliance", "horde", "neutral"}
PER_REALM_SETTING = "markets.per_realm"      # True: the addon's data goes to per-realm markets (C-22)


@dataclass(frozen=True)
class Market:
    market_id: str
    region: str
    ruleset: str | None
    faction: str | None
    house_type: str            # faction | neutral | unknown
    provisional: bool = False
    note: str | None = None
    realm: str | None = None   # per-realm markets only (the realm's slug); None = one market per region/ruleset


def realm_slug(realm: str | None) -> str | None:
    """'Living Flame' -> 'living-flame'; None for no realm."""
    s = re.sub(r"[^a-z0-9]+", "-", (realm or "").lower()).strip("-")
    return s[:40] or None


def per_realm(repo) -> bool:
    try:
        return bool(repo.get_setting(PER_REALM_SETTING))
    except Exception:  # noqa: BLE001 - no settings table: the default (off)
        return False


def canonical_market(region: str, ruleset: str, faction: str, realm: str | None = None) -> Market:
    region, ruleset, faction = region.lower(), ruleset.lower(), faction.lower()
    if region not in REGIONS:
        raise ValueError(f"unknown region {region!r}")
    if ruleset not in RULESETS:
        raise ValueError(f"unknown ruleset {ruleset!r}")
    if faction not in FACTIONS:
        raise ValueError(f"unknown faction {faction!r}")
    slug = realm_slug(realm)
    return Market(
        market_id=f"forever.{region}.{ruleset}.r-{slug}.{faction}" if slug else f"forever.{region}.{ruleset}.{faction}",
        region=region, ruleset=ruleset, faction=faction,
        house_type="neutral" if faction == "neutral" else "faction", realm=slug,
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
