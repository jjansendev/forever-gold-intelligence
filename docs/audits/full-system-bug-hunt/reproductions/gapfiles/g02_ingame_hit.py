"""GAP-002: the same item scored from the game's stats (in-game cache, preferred source) vs the client files.
Hit/crit/defense/dodge/parry/block from GetItemStats map to *_rating keys that no default weight has."""
import sys, json
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.gear import rules, itemstats, upgrades
w = rules.DEFAULT_WEIGHTS["WARRIOR"]["Arms"]
# files path: client data gives base stats + equip aura 54 -> "hit"
cat = {"stats": json.dumps({"base": {"str": 10}, "equip": {"hit": 1}}), "armor": 300}
pf = upgrades.profile(cat)
print("files :", rules.score(pf["stats"], w))
row = {"stats": json.dumps({"ITEM_MOD_STRENGTH_SHORT": 10, "ITEM_MOD_HIT_RATING_SHORT": 1}), "armor": 300}
pg = itemstats.ingame_profile(row, cat)
print("ingame:", rules.score(pg["stats"], w))
tank = rules.DEFAULT_WEIGHTS["WARRIOR"]["Protection"]
row2 = {"stats": json.dumps({"ITEM_MOD_STAMINA_SHORT": 10, "ITEM_MOD_DEFENSE_SKILL_RATING_SHORT": 7}), "armor": 500}
print("tank ingame:", rules.score(itemstats.ingame_profile(row2, None)["stats"], tank))
