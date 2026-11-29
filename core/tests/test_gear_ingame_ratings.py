"""GB-169 (GAP-002, repro g02_ingame_hit.py): hit / crit / defense / dodge / parry / block read from the
game's own stats (GetItemStats, the preferred source) score like the same item from the client files."""
import json

from goldintel.gear import itemstats, rules, upgrades


def test_ingame_hit_scores_like_the_client_files():
    w = rules.DEFAULT_WEIGHTS["WARRIOR"]["Arms"]
    cat = {"stats": json.dumps({"base": {"str": 10}, "equip": {"hit": 1}}), "armor": 300}
    files = rules.score(upgrades.profile(cat)["stats"], w)
    row = {"stats": json.dumps({"ITEM_MOD_STRENGTH_SHORT": 10, "ITEM_MOD_HIT_RATING_SHORT": 1}), "armor": 300}
    game = rules.score(itemstats.ingame_profile(row, cat)["stats"], w)
    assert game["score"] == files["score"] == 10 * 1.0 + 1 * 15 + 300 * 0.005
    assert game["unscored"] == []


def test_ingame_tank_stats_are_scored():
    tank = rules.DEFAULT_WEIGHTS["WARRIOR"]["Protection"]
    row = {"stats": json.dumps({"ITEM_MOD_STAMINA_SHORT": 10, "ITEM_MOD_DEFENSE_SKILL_RATING_SHORT": 7,
                                "ITEM_MOD_DODGE_RATING_SHORT": 1, "ITEM_MOD_PARRY_RATING_SHORT": 1,
                                "ITEM_MOD_BLOCK_RATING_SHORT": 2}), "armor": 500}
    r = rules.score(itemstats.ingame_profile(row, None)["stats"], tank)
    assert r["unscored"] == []
    assert r["score"] == round(10 * 1.0 + 7 * 1.5 + 1 * 12 + 1 * 10 + 2 * 5 + 500 * 0.06, 2)


def test_key_spellings_and_implausible_values():
    assert rules.ingame_key("ITEM_MOD_HIT_MELEE_RATING_SHORT", 1) == "hit"
    assert rules.ingame_key("ITEM_MOD_CRIT_SPELL_RATING_SHORT", 1) == "spellcrit"
    # a client reporting real ratings (e.g. 14) is not scored as 14 % hit: shown, unscored
    assert rules.ingame_key("ITEM_MOD_HIT_RATING_SHORT", 14) == "hit_rating"
    assert rules.ingame_key("ITEM_MOD_SOMETHING_NEW", 3) == "ITEM_MOD_SOMETHING_NEW"
    w = rules.DEFAULT_WEIGHTS["ROGUE"]["Combat"]
    st = upgrades.profile({"stats": json.dumps({"base": {"agi": 5}})},
                          ingame={"ITEM_MOD_AGILITY_SHORT": 5, "ITEM_MOD_CRIT_RATING_SHORT": 1}, variant=True)["stats"]
    assert rules.score(st, w)["parts"]["crit"][2] == 13
