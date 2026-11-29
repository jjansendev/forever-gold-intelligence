"""Classic-era gear rules for "Upgrades for you": who can use what, which slot an item goes in, which
talent tree makes the build, and the default stat weights per class and spec.

Proficiency rules are Classic's (Forever is a Classic-era ruleset): cloth for everyone; leather for all
but mages, priests and warlocks; mail for warriors and paladins, and hunters and shamans from level 40;
plate for warriors and paladins from level 40; shields for warriors, paladins and shamans. Weapon lists
are the types each class can train. Which weapon skills a character has actually trained isn't
recorded, so other usable types are allowed and flagged "may need training".

DEFAULT_WEIGHTS are community default weights (approximate Classic-era values, relative to the spec's
main stat = 1.0), not measured on Forever: they are a starting point and editable on the page.
"""
from __future__ import annotations

# class file (UnitClass) -> client class id (AllowableClass bit = 1 << (id - 1))
CLASS_ID = {"WARRIOR": 1, "PALADIN": 2, "HUNTER": 3, "ROGUE": 4, "PRIEST": 5, "SHAMAN": 7, "MAGE": 8,
            "WARLOCK": 9, "DRUID": 11}
CLASS_NAME = {"WARRIOR": "Warrior", "PALADIN": "Paladin", "HUNTER": "Hunter", "ROGUE": "Rogue", "PRIEST": "Priest",
              "SHAMAN": "Shaman", "MAGE": "Mage", "WARLOCK": "Warlock", "DRUID": "Druid"}
# talent tabs in the client's order (tab 1, 2, 3)
TREES = {"WARRIOR": ("Arms", "Fury", "Protection"), "PALADIN": ("Holy", "Protection", "Retribution"),
         "HUNTER": ("Beast Mastery", "Marksmanship", "Survival"), "ROGUE": ("Assassination", "Combat", "Subtlety"),
         "PRIEST": ("Discipline", "Holy", "Shadow"), "SHAMAN": ("Elemental", "Enhancement", "Restoration"),
         "MAGE": ("Arcane", "Fire", "Frost"), "WARLOCK": ("Affliction", "Demonology", "Destruction"),
         "DRUID": ("Balance", "Feral Combat", "Restoration")}
# no talent points yet (below level 10): the usual leveling build
LEVELING = {"WARRIOR": "Arms", "PALADIN": "Retribution", "HUNTER": "Beast Mastery", "ROGUE": "Combat",
            "PRIEST": "Shadow", "SHAMAN": "Enhancement", "MAGE": "Frost", "WARLOCK": "Affliction", "DRUID": "Feral Combat"}

# ── item classes ───────────────────────────────────────────────────────────────────────────────
WEAPON, ARMOR = 2, 4
WEAPON_TYPES = {0: "One-handed axe", 1: "Two-handed axe", 2: "Bow", 3: "Gun", 4: "One-handed mace",
                5: "Two-handed mace", 6: "Polearm", 7: "One-handed sword", 8: "Two-handed sword", 10: "Staff",
                13: "Fist weapon", 14: "Miscellaneous", 15: "Dagger", 16: "Thrown", 18: "Crossbow", 19: "Wand",
                20: "Fishing pole"}
ARMOR_TYPES = {0: "Miscellaneous", 1: "Cloth", 2: "Leather", 3: "Mail", 4: "Plate", 6: "Shield", 7: "Libram",
               8: "Idol", 9: "Totem"}
CLASS_WEAPONS = {
    "WARRIOR": {0, 1, 2, 3, 4, 5, 6, 7, 8, 10, 13, 14, 15, 16, 18},
    "PALADIN": {0, 1, 4, 5, 6, 7, 8, 14},
    "HUNTER": {0, 1, 2, 3, 6, 7, 8, 10, 13, 14, 15, 16, 18},
    "ROGUE": {2, 3, 4, 7, 13, 14, 15, 16, 18},
    "PRIEST": {4, 10, 14, 15, 19},
    "SHAMAN": {0, 1, 4, 5, 10, 13, 14, 15},
    "MAGE": {7, 10, 14, 15, 19},
    "WARLOCK": {7, 10, 14, 15, 19},
    "DRUID": {4, 5, 10, 13, 14, 15},
}
SHIELD_CLASSES = {"WARRIOR", "PALADIN", "SHAMAN"}
RELIC = {7: "PALADIN", 8: "DRUID", 9: "SHAMAN"}
# dual wield: rogues from the start, warriors and hunters train it at 20
DUAL_WIELD = {"ROGUE": 1, "WARRIOR": 20, "HUNTER": 20}

# inventory type -> slot group (and the equipment slots it compares against)
INV_GROUP = {1: "head", 2: "neck", 3: "shoulder", 5: "chest", 20: "chest", 6: "waist", 7: "legs", 8: "feet",
             9: "wrist", 10: "hands", 11: "finger", 12: "trinket", 16: "back",
             13: "one_hand", 21: "main_hand", 22: "off_hand", 14: "off_hand", 23: "off_hand", 17: "two_hand",
             15: "ranged", 25: "ranged", 26: "ranged", 28: "ranged"}
GROUP_SLOTS = {"head": (1,), "neck": (2,), "shoulder": (3,), "chest": (5,), "waist": (6,), "legs": (7,),
               "feet": (8,), "wrist": (9,), "hands": (10,), "finger": (11, 12), "trinket": (13, 14), "back": (15,),
               "main_hand": (16,), "off_hand": (17,), "two_hand": (16, 17), "one_hand": (16, 17), "ranged": (18,)}
SLOT_NAME = {1: "Head", 2: "Neck", 3: "Shoulder", 4: "Shirt", 5: "Chest", 6: "Waist", 7: "Legs", 8: "Feet",
             9: "Wrist", 10: "Hands", 11: "Finger 1", 12: "Finger 2", 13: "Trinket 1", 14: "Trinket 2", 15: "Back",
             16: "Main hand", 17: "Off hand", 18: "Ranged / relic", 19: "Tabard"}
# the page's slot filter: a group the user picks -> the slots it shows
FILTER_SLOTS = {"head": {1}, "neck": {2}, "shoulder": {3}, "chest": {5}, "waist": {6}, "legs": {7}, "feet": {8},
                "wrist": {9}, "hands": {10}, "finger": {11, 12}, "trinket": {13, 14}, "back": {15},
                "weapon": {16, 17}, "main_hand": {16}, "off_hand": {17}, "ranged": {18}}


def usable(cls: str, level: int, item: dict, *, level_ahead: int = 0) -> tuple[bool, str | None, list[str]]:
    """Can this class use the item at this level? -> (ok, reason if not, flags).
    item: class_id, subclass_id, inv_type, allow_class, req_level."""
    flags: list[str] = []
    cid = CLASS_ID.get(cls)
    if cid is None:
        return False, "unknown class", flags
    ac = item.get("allow_class")
    if ac not in (None, 0, -1) and not (int(ac) & (1 << (cid - 1))):
        return False, "not for your class", flags
    req = item.get("req_level") or 0
    if req > level + level_ahead:
        return False, "level too high", flags
    if req > level:
        flags.append(f"needs level {req}")
    ic, sub, inv = item.get("class_id"), item.get("subclass_id"), item.get("inv_type")
    reach = level + level_ahead
    if ic == ARMOR:
        if sub == 2 and cls in ("MAGE", "PRIEST", "WARLOCK"):
            return False, "can't wear leather", flags
        if sub == 3:
            if cls in ("HUNTER", "SHAMAN"):
                if reach < 40:
                    return False, "mail from level 40", flags
                if level < 40:
                    flags.append("mail from level 40")
            elif cls not in ("WARRIOR", "PALADIN"):
                return False, "can't wear mail", flags
        if sub == 4:
            if cls not in ("WARRIOR", "PALADIN"):
                return False, "can't wear plate", flags
            if reach < 40:
                return False, "plate from level 40", flags
            if level < 40:
                flags.append("plate from level 40")
        if sub == 6 and cls not in SHIELD_CLASSES:
            return False, "can't use shields", flags
        if sub in RELIC and RELIC[sub] != cls:
            return False, f"{ARMOR_TYPES[sub].lower()}s are for {CLASS_NAME[RELIC[sub]]}s", flags
        if sub not in ARMOR_TYPES:
            return False, "unknown armour type", flags
    elif ic == WEAPON:
        if sub not in CLASS_WEAPONS.get(cls, set()):
            return False, "weapon type your class can't use", flags
    else:
        return False, "not gear", flags
    if inv not in INV_GROUP:
        return False, "not an equipment slot compared here", flags
    return True, None, flags


def can_dual_wield(cls: str, level: int) -> bool:
    return level >= DUAL_WIELD.get(cls, 999)


def spec_of(cls: str, talents: list[dict]) -> dict:
    """The build from the tree with the most points. talents: [{tab, name, points}]."""
    trees = TREES.get(cls)
    if not trees:
        return {"spec": None, "basis": "unknown class"}
    pts = {int(t["tab"]): t["points"] for t in talents if t.get("points") is not None and t.get("tab")}
    total = sum(pts.values())
    if not talents:
        return {"spec": LEVELING[cls], "basis": "no talent data from the addon yet: usual leveling build assumed",
                "points": {}, "assumed": True}
    if total == 0:
        return {"spec": LEVELING[cls], "basis": "no talent points spent: usual leveling build assumed",
                "points": {}, "assumed": True}
    best = max(pts.values())
    top = [tab for tab, p in sorted(pts.items()) if p == best]
    names = {tab: (trees[tab - 1] if 1 <= tab <= len(trees) else f"tree {tab}") for tab in pts}
    spec = names[top[0]]
    split = "/".join(f"{pts.get(i, 0)}" for i in range(1, len(trees) + 1))
    basis = f"most talent points in {spec} ({split})"
    if len(top) > 1:
        basis += f"; tied with {', '.join(names[t] for t in top[1:])}, first tree used"
    return {"spec": spec, "basis": basis, "points": {names[t]: p for t, p in pts.items()}, "assumed": False}


# ── stats ─────────────────────────────────────────────────────────────────────────────────────
STAT_LABEL = {"str": "Strength", "agi": "Agility", "sta": "Stamina", "int": "Intellect", "spi": "Spirit",
              "armor": "Armour", "ap": "Attack power", "rap": "Ranged attack power", "sp": "Spell damage",
              "heal": "Healing", "hit": "Hit %", "crit": "Crit %", "spellhit": "Spell hit %", "spellcrit": "Spell crit %",
              "mp5": "Mana per 5 s", "def": "Defense", "dodge": "Dodge %", "parry": "Parry %", "block": "Block %",
              "blockval": "Block value", "dps": "Weapon DPS (melee)", "rdps": "Weapon DPS (ranged)",
              "sp_fire": "Fire damage", "sp_frost": "Frost damage", "sp_shadow": "Shadow damage",
              "sp_nature": "Nature damage", "sp_arcane": "Arcane damage", "sp_holy": "Holy damage"}
# GetItemStats keys (the addon, for the exact link) -> stat keys; anything else is kept and shown, not scored
INGAME_STAT = {"ITEM_MOD_STRENGTH_SHORT": "str", "ITEM_MOD_AGILITY_SHORT": "agi", "ITEM_MOD_STAMINA_SHORT": "sta",
               "ITEM_MOD_INTELLECT_SHORT": "int", "ITEM_MOD_SPIRIT_SHORT": "spi", "RESISTANCE0_NAME": "armor",
               "ITEM_MOD_DAMAGE_PER_SECOND_SHORT": "weapon_dps", "ITEM_MOD_ATTACK_POWER_SHORT": "ap",
               "ITEM_MOD_RANGED_ATTACK_POWER_SHORT": "rap", "ITEM_MOD_SPELL_POWER_SHORT": "sp",
               "ITEM_MOD_SPELL_DAMAGE_DONE_SHORT": "sp", "ITEM_MOD_SPELL_HEALING_DONE_SHORT": "heal",
               "ITEM_MOD_MANA_REGENERATION_SHORT": "mp5", "ITEM_MOD_POWER_REGEN0_SHORT": "mp5",
               "ITEM_MOD_DEFENSE_SKILL_RATING_SHORT": "def", "ITEM_MOD_BLOCK_VALUE_SHORT": "blockval",
               "ITEM_MOD_MANA_SHORT": "mana", "ITEM_MOD_HEALTH_SHORT": "health"}
# GB-169: the game's hit/crit/dodge/parry/block "ratings" -> the percentage keys the weights (and the
# client-file path, equip auras) use. Classic-era items carry these as whole percentages (+1 = 1 %); every
# key spelling seen in Classic-family clients is accepted (Forever's exact keys: in-client check V-02).
# Defense is skill points on both paths ("def"). A value above INGAME_PCT_MAX can't be a Classic
# percentage (the client would be reporting real ratings): it stays under its *_rating key, shown but not
# scored, rather than scored 10x too high.
INGAME_PCT = {"ITEM_MOD_HIT_RATING_SHORT": "hit", "ITEM_MOD_HIT_MELEE_RATING_SHORT": "hit",
              "ITEM_MOD_HIT_RANGED_RATING_SHORT": "hit", "ITEM_MOD_CRIT_RATING_SHORT": "crit",
              "ITEM_MOD_CRIT_MELEE_RATING_SHORT": "crit", "ITEM_MOD_CRIT_RANGED_RATING_SHORT": "crit",
              "ITEM_MOD_HIT_SPELL_RATING_SHORT": "spellhit", "ITEM_MOD_SPELL_HIT_RATING_SHORT": "spellhit",
              "ITEM_MOD_CRIT_SPELL_RATING_SHORT": "spellcrit", "ITEM_MOD_SPELL_CRIT_RATING_SHORT": "spellcrit",
              "ITEM_MOD_DODGE_RATING_SHORT": "dodge", "ITEM_MOD_PARRY_RATING_SHORT": "parry",
              "ITEM_MOD_BLOCK_RATING_SHORT": "block", "ITEM_MOD_BLOCK_CHANCE_SHORT": "block"}
INGAME_PCT_MAX = 10


def ingame_key(key: str, value) -> str:
    """The stat key for one GetItemStats entry (unknown keys are kept as they are: shown, not scored)."""
    pct = INGAME_PCT.get(key)
    if pct:
        if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value <= INGAME_PCT_MAX:
            return pct
        return pct + "_rating"
    return INGAME_STAT.get(key, key)


def _w(**kw) -> dict:
    return kw


_MELEE = dict(str=1.0, agi=0.7, sta=0.3, ap=0.5, crit=14, hit=15, armor=0.005, dps=7, rdps=0.3)
_TANK = dict(sta=1.0, armor=0.06, def_=1.5, dodge=12, parry=10, block=5, blockval=0.3, str=0.5, agi=0.6, hit=6, dps=2)
_CASTER = dict(sp=1.0, int=0.4, spi=0.15, sta=0.2, spellhit=12, spellcrit=9, mp5=1.0, rdps=0.5)
_HEALER = dict(heal=1.0, int=0.7, spi=0.4, mp5=2.0, spellcrit=7, sta=0.2, rdps=0.3)


def _fix(d: dict) -> dict:
    return {("def" if k == "def_" else k): v for k, v in d.items()}


DEFAULT_WEIGHTS: dict[str, dict[str, dict]] = {
    "WARRIOR": {"Arms": _fix(_MELEE), "Fury": _fix(_MELEE), "Protection": _fix(_TANK)},
    "PALADIN": {"Holy": _fix({**_HEALER, "spi": 0.2, "mp5": 2.0, "spellcrit": 10}),
                "Protection": _fix({**_TANK, "sp": 0.5, "int": 0.3}),
                "Retribution": _fix({**_MELEE, "agi": 0.6, "crit": 13, "hit": 14, "int": 0.2, "sp": 0.2, "dps": 6})},
    "HUNTER": {t: _fix(dict(agi=1.1 if t == "Survival" else 1.0, rap=0.45, ap=0.05, crit=15, hit=17, int=0.3,
                            sta=0.3, str=0.05, armor=0.003, rdps=8, dps=1)) for t in TREES["HUNTER"]},
    "ROGUE": {t: _fix(dict(agi=1.0, str=0.5, ap=0.5, crit=13, hit=16, sta=0.3, armor=0.003, dps=6, rdps=0.2))
              for t in TREES["ROGUE"]},
    "PRIEST": {"Discipline": _fix(_HEALER), "Holy": _fix({**_HEALER, "spi": 0.6}),
               "Shadow": _fix({**_CASTER, "int": 0.3, "spi": 0.3, "spellcrit": 4, "sta": 0.3, "sp_shadow": 1.0})},
    "SHAMAN": {"Elemental": _fix({**_CASTER, "spellcrit": 10, "spellhit": 11, "mp5": 1.2, "sp_nature": 1.0, "rdps": 0}),
               "Enhancement": _fix({**_MELEE, "agi": 0.6, "crit": 12, "hit": 13, "int": 0.3, "rdps": 0}),
               "Restoration": _fix({**_HEALER, "mp5": 2.5, "spi": 0.2, "rdps": 0})},
    "MAGE": {"Arcane": _fix({**_CASTER, "sp_arcane": 1.0}), "Fire": _fix({**_CASTER, "sp_fire": 1.0}),
             "Frost": _fix({**_CASTER, "sp_frost": 1.0})},
    "WARLOCK": {t: _fix({**_CASTER, "int": 0.3, "sta": 0.4, "spi": 0.1, "spellcrit": 6, "sp_shadow": 1.0,
                         **({"sp_fire": 1.0} if t == "Destruction" else {})}) for t in TREES["WARLOCK"]},
    "DRUID": {"Balance": _fix({**_CASTER, "spi": 0.2, "spellhit": 11, "sp_arcane": 0.5, "sp_nature": 0.5, "rdps": 0}),
              "Feral Combat": _fix(dict(agi=1.0, str=1.0, ap=0.5, crit=12, hit=12, sta=0.5, armor=0.02, dps=0)),
              "Restoration": _fix({**_HEALER, "int": 0.6, "spi": 0.5, "spellcrit": 6, "rdps": 0})},
}
WEIGHTS_LABEL = "community default weights (approximate Classic-era values, not measured on Forever), editable"
OFF_HAND_DPS_FACTOR = 0.5        # Classic: off-hand hits do half damage


def weapon_dps(item: dict) -> float | None:
    lo, hi, spd = item.get("dmg_min"), item.get("dmg_max"), item.get("speed_ms")
    if hi and spd:
        return round(((lo or 0) + hi) / 2 / (spd / 1000), 2)
    return None


def score(stats: dict, weights: dict, *, dps: float | None = None, slot_kind: str = "armor") -> dict:
    """Weighted sum of the item's stats. slot_kind: armor | melee | off_hand | ranged.
    -> {score, parts: {stat: (amount, weight, points)}, unscored: [stat keys without a weight]}."""
    parts, unscored, total = {}, [], 0.0
    for k, v in (stats or {}).items():
        if not v:
            continue
        w = weights.get(k)
        if w is None:
            unscored.append(k)
            continue
        pts = v * w
        parts[k] = (v, w, round(pts, 2))
        total += pts
    if dps:
        key = "rdps" if slot_kind == "ranged" else "dps"
        w = weights.get(key) or 0
        if slot_kind == "off_hand":
            w *= OFF_HAND_DPS_FACTOR
        if w:
            parts[key] = (dps, round(w, 3), round(dps * w, 2))
            total += dps * w
    return {"score": round(total, 2), "parts": parts, "unscored": sorted(unscored)}
