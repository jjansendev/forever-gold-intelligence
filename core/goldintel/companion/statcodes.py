"""Short stat codes in GoldIntelDB.itemStats (addon export format 3).

The addon (Gear.lua ns.STAT_CODES) stores each GetItemStats key of the item stats cache under a short
code ("ITEM_MOD_INTELLECT_SHORT" -> "INT", "RESISTANCE0_NAME" -> "ARM"): the cache is most of the
SavedVariables file, and the long keys were most of the cache. A key with no code is stored as the game
gave it. Format 1/2 saves (and entries a format-3 addon hasn't converted yet) carry the long keys, so
the reader takes both: expand() gives the game's own keys back, and everything after the import
(item_link_stats.stats, Upgrades for you) keeps seeing them as before.

Keep this table identical to Gear.lua's ns.STAT_CODES (core/tests/test_sync_statcodes.py checks it).
"""
from __future__ import annotations

STAT_CODES: dict[str, str] = {
    # primary stats, armour, health / mana
    "ITEM_MOD_STRENGTH_SHORT": "STR", "ITEM_MOD_AGILITY_SHORT": "AGI", "ITEM_MOD_STAMINA_SHORT": "STA",
    "ITEM_MOD_INTELLECT_SHORT": "INT", "ITEM_MOD_SPIRIT_SHORT": "SPI", "RESISTANCE0_NAME": "ARM",
    "ITEM_MOD_EXTRA_ARMOR_SHORT": "XARM", "ITEM_MOD_HEALTH_SHORT": "HP", "ITEM_MOD_MANA_SHORT": "MANA",
    "ITEM_MOD_HEALTH_REGEN_SHORT": "HP5", "ITEM_MOD_HEALTH_REGENERATION_SHORT": "HP5B",
    "ITEM_MOD_MANA_REGENERATION_SHORT": "MP5", "ITEM_MOD_POWER_REGEN0_SHORT": "MP5B",
    # weapon / physical
    "ITEM_MOD_DAMAGE_PER_SECOND_SHORT": "DPS", "ITEM_MOD_ATTACK_POWER_SHORT": "AP",
    "ITEM_MOD_RANGED_ATTACK_POWER_SHORT": "RAP", "ITEM_MOD_FERAL_ATTACK_POWER_SHORT": "FAP",
    "ITEM_MOD_MELEE_ATTACK_POWER_SHORT": "MAP",
    "ITEM_MOD_ATTACK_POWER_VS_BEAST_SHORT": "APBE", "ITEM_MOD_ATTACK_POWER_VS_DEMON_SHORT": "APDE",
    "ITEM_MOD_ATTACK_POWER_VS_DRAGONKIN_SHORT": "APDR", "ITEM_MOD_ATTACK_POWER_VS_ELEMENTAL_SHORT": "APEL",
    "ITEM_MOD_ATTACK_POWER_VS_GIANT_SHORT": "APGI", "ITEM_MOD_ATTACK_POWER_VS_HUMANOID_SHORT": "APHU",
    "ITEM_MOD_ATTACK_POWER_VS_MECHANICAL_SHORT": "APME", "ITEM_MOD_ATTACK_POWER_VS_UNDEAD_SHORT": "APUN",
    "ITEM_MOD_EXPERTISE_RATING_SHORT": "EXP", "ITEM_MOD_ARMOR_PENETRATION_RATING_SHORT": "ARPEN",
    "ITEM_MOD_HASTE_RATING_SHORT": "HASTE", "ITEM_MOD_RESILIENCE_RATING_SHORT": "RESIL",
    # spell power
    "ITEM_MOD_SPELL_POWER_SHORT": "SP", "ITEM_MOD_SPELL_DAMAGE_DONE_SHORT": "SD",
    "ITEM_MOD_SPELL_HEALING_DONE_SHORT": "HEAL", "ITEM_MOD_SPELL_PENETRATION_SHORT": "SPEN",
    "ITEM_MOD_HOLY_DAMAGE_DONE_SHORT": "SDHO", "ITEM_MOD_FIRE_DAMAGE_DONE_SHORT": "SDFI",
    "ITEM_MOD_NATURE_DAMAGE_DONE_SHORT": "SDNA", "ITEM_MOD_FROST_DAMAGE_DONE_SHORT": "SDFR",
    "ITEM_MOD_SHADOW_DAMAGE_DONE_SHORT": "SDSH", "ITEM_MOD_ARCANE_DAMAGE_DONE_SHORT": "SDAR",
    "ITEM_MOD_PHYSICAL_DAMAGE_DONE_SHORT": "SDPH",
    "ITEM_MOD_SPELL_DAMAGE_VS_BEAST_SHORT": "SDVBE", "ITEM_MOD_SPELL_DAMAGE_VS_DEMON_SHORT": "SDVDE",
    "ITEM_MOD_SPELL_DAMAGE_VS_DRAGONKIN_SHORT": "SDVDR", "ITEM_MOD_SPELL_DAMAGE_VS_ELEMENTAL_SHORT": "SDVEL",
    "ITEM_MOD_SPELL_DAMAGE_VS_GIANT_SHORT": "SDVGI", "ITEM_MOD_SPELL_DAMAGE_VS_HUMANOID_SHORT": "SDVHU",
    "ITEM_MOD_SPELL_DAMAGE_VS_MECHANICAL_SHORT": "SDVME", "ITEM_MOD_SPELL_DAMAGE_VS_UNDEAD_SHORT": "SDVUN",
    # hit / crit / avoidance (each spelling its own code: the app tells them apart, rules.INGAME_PCT)
    "ITEM_MOD_HIT_RATING_SHORT": "HIT", "ITEM_MOD_HIT_MELEE_RATING_SHORT": "HITM",
    "ITEM_MOD_HIT_RANGED_RATING_SHORT": "HITR", "ITEM_MOD_HIT_SPELL_RATING_SHORT": "HITS",
    "ITEM_MOD_SPELL_HIT_RATING_SHORT": "SPHIT", "ITEM_MOD_CRIT_RATING_SHORT": "CRIT",
    "ITEM_MOD_CRIT_MELEE_RATING_SHORT": "CRITM", "ITEM_MOD_CRIT_RANGED_RATING_SHORT": "CRITR",
    "ITEM_MOD_CRIT_SPELL_RATING_SHORT": "CRITS", "ITEM_MOD_SPELL_CRIT_RATING_SHORT": "SPCRIT",
    "ITEM_MOD_DEFENSE_SKILL_RATING_SHORT": "DEF", "ITEM_MOD_DODGE_RATING_SHORT": "DODGE",
    "ITEM_MOD_PARRY_RATING_SHORT": "PARRY", "ITEM_MOD_BLOCK_RATING_SHORT": "BLK",
    "ITEM_MOD_BLOCK_CHANCE_SHORT": "BLKC", "ITEM_MOD_BLOCK_VALUE_SHORT": "BV",
    # resistances (both spellings the client reports)
    "RESISTANCE1_NAME": "R1", "RESISTANCE2_NAME": "R2", "RESISTANCE3_NAME": "R3", "RESISTANCE4_NAME": "R4",
    "RESISTANCE5_NAME": "R5", "RESISTANCE6_NAME": "R6",
    "ITEM_MOD_HOLY_RESISTANCE_SHORT": "RHO", "ITEM_MOD_FIRE_RESISTANCE_SHORT": "RFI",
    "ITEM_MOD_NATURE_RESISTANCE_SHORT": "RNA", "ITEM_MOD_FROST_RESISTANCE_SHORT": "RFR",
    "ITEM_MOD_SHADOW_RESISTANCE_SHORT": "RSH", "ITEM_MOD_ARCANE_RESISTANCE_SHORT": "RAR",
    # weapon and profession skills
    "ITEM_MOD_AXES_SHORT": "WAXE", "ITEM_MOD_TWOHANDED_AXES_SHORT": "WAXE2", "ITEM_MOD_SWORDS_SHORT": "WSWD",
    "ITEM_MOD_TWOHANDED_SWORDS_SHORT": "WSWD2", "ITEM_MOD_MACES_SHORT": "WMACE",
    "ITEM_MOD_TWOHANDED_MACES_SHORT": "WMACE2", "ITEM_MOD_DAGGERS_SHORT": "WDAG",
    "ITEM_MOD_FIST_WEAPONS_SHORT": "WFIST", "ITEM_MOD_POLEARMS_SHORT": "WPOLE", "ITEM_MOD_STAVES_SHORT": "WSTAFF",
    "ITEM_MOD_BOWS_SHORT": "WBOW", "ITEM_MOD_GUNS_SHORT": "WGUN", "ITEM_MOD_CROSSBOWS_SHORT": "WXBOW",
    "ITEM_MOD_THROWN_SHORT": "WTHR", "ITEM_MOD_WANDS_SHORT": "WWAND", "ITEM_MOD_UNARMED_SHORT": "WUNARM",
    "ITEM_MOD_FISHING_SHORT": "FISH", "ITEM_MOD_MINING_SHORT": "MINE", "ITEM_MOD_HERBALISM_SHORT": "HERB",
    "ITEM_MOD_SKINNING_SHORT": "SKIN",
}
LONG_KEYS: dict[str, str] = {v: k for k, v in STAT_CODES.items()}


def expand(stats) -> dict:
    """An itemStats entry's `s` with the game's own keys: short codes (format 3) expanded, long keys and
    unknown keys kept. When both forms of one stat are there, the long one wins (it was written first)."""
    if not isinstance(stats, dict):
        return stats
    out: dict = {}
    for k, v in stats.items():
        long_key = LONG_KEYS.get(k) if isinstance(k, str) else None
        if long_key is None:
            out[k] = v
        elif long_key not in stats:
            out[long_key] = v
    return out


def expand_entries(saved) -> dict:
    """GoldIntelDB.itemStats with every entry's stats under the game's keys (a new dict; entries that
    need no change are shared, not copied)."""
    if not isinstance(saved, dict):
        return saved
    out = {}
    for key, e in saved.items():
        s = e.get("s") if isinstance(e, dict) else None
        if isinstance(s, dict) and any(isinstance(k, str) and k in LONG_KEYS for k in s):
            e = dict(e)
            e["s"] = expand(s)
        out[key] = e
    return out
