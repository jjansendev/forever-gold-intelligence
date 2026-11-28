"""In-game item stats per variant (addon GoldIntelDB.itemStats -> item_link_stats) and how Upgrades for
you uses them: variant matching, source preference, items the client files lack, and the stats check.
All ids and stats are SYNTHETIC."""
import json
import logging

from goldintel.api.server import App
from goldintel.companion.importer import import_export
from goldintel.db.repository import SQLiteRepository
from goldintel.gear import itemstats, rules

from test_upgrades import (MKT, NEW_SWORD, NOW, OLD_SWORD, RING_NEW, SHIELD, SUFFIX_BELT, H, IngestService, _world)

WRIST_ONLY_IN_GAME = 9_800_050


def test_variant_keys_match_the_addon_and_ah_keys():
    assert itemstats.key_from_link("|cff1eff00|Hitem:15210:1897:0:0:0:0:1017:0:60:0:0:0:2:12718:42|h[x]|h|r") == "15210:1017:42.12718"
    assert itemstats.key_from_link("item:15210:0:0:0:0:0:1017:99:12:0:0:0:2:42:12718") == "15210:1017:42.12718"
    assert itemstats.key_from_link("item:2825::::::-19:1234:40") == "2825:-19.1234:"
    assert itemstats.key_from_link("item:3892::::::::40") == "3892::"
    assert itemstats.key_from_link("item:4566:0:0:0:0:0:0:0:60:0:0:0:1:12919") == "4566::12919"
    assert itemstats.key_from_link("Linen") is None
    # AH item keys: plain and modifier-only are the base item; Blizzard bonus lists are the suffix
    assert itemstats.key_from_item_key("4566") == "4566::"
    assert itemstats.key_from_item_key("4566|bz:;28=5239") == "4566::"
    assert itemstats.key_from_item_key("4566|bz:12919;") == "4566::12919"
    assert itemstats.key_from_item_key("4566|bz:12919;28=5251") == "4566::12919"
    assert itemstats.key_from_item_key("4566|bz:42.12718;") == "4566::42.12718"
    assert itemstats.key_from_item_key("4566|sfx:1017") == "4566:1017:"
    assert itemstats.key_from_item_key("4566|fyi:3") is None
    assert itemstats.parse_key("2825:-19.1234:")["suffix_id"] == -19 and itemstats.parse_key("x::") is None


SV = """GoldIntelDB = {
 ["schema"] = 1,
 ["itemStats"] = {
  ["4566::12919"] = { ["t"] = 1795000000, ["u"] = 1795000100, ["s"] = { ["ITEM_MOD_STRENGTH_SHORT"] = 5, ["ITEM_MOD_STAMINA_SHORT"] = 5 },
                      ["d"] = { 20, 45 }, ["sp"] = 2.6, ["e"] = "INVTYPE_WEAPON", ["c"] = 2, ["sc"] = 7, ["q"] = 2, ["r"] = 18, ["l"] = 23 },
  ["897::"] = { ["t"] = 1795000000, ["s"] = { ["ITEM_MOD_AGILITY_SHORT"] = 2, ["RESISTANCE0_NAME"] = 31 }, ["e"] = "INVTYPE_WRIST", ["c"] = 4, ["sc"] = 2 },
  ["2825:-19.1234:"] = { ["t"] = 1795000000, ["s"] = { } },
  ["bad key"] = { ["t"] = 1795000000 },
  ["15::"] = { ["s"] = { } },
 },
}
"""


def test_importer_reads_the_cache_and_accepts_old_saves(tmp_path, caplog):
    repo = SQLiteRepository(str(tmp_path / "i.db"))
    rep = import_export(repo, b'GoldIntelDB = { ["schema"] = 1 }')          # no cache: older addon
    assert rep.item_stats == 0
    caplog.set_level(logging.INFO, logger="goldintel.gear")
    rep = import_export(repo, SV.encode())
    assert rep.item_stats == 3                                 # malformed key / no time dropped
    rows = {r["item_string"]: dict(r) for r in repo.query("SELECT * FROM item_link_stats")}
    sw = rows["4566::12919"]
    assert sw["item_id"] == 4566 and sw["suffix_id"] is None and json.loads(sw["bonus_ids"]) == [12919]
    assert json.loads(sw["stats"]) == {"ITEM_MOD_STAMINA_SHORT": 5.0, "ITEM_MOD_STRENGTH_SHORT": 5.0}
    assert (sw["dmg_min"], sw["dmg_max"], sw["speed"], sw["inv_type"], sw["req_level"]) == (20, 45, 2.6, 13, 18)
    assert sw["observed_at"] == 1_795_000_000_000
    assert rows["897::"]["armor"] == 31 and rows["897::"]["inv_type"] == 9
    assert rows["2825:-19.1234:"]["suffix_id"] == -19 and rows["2825:-19.1234:"]["stats"] == "{}"
    assert any("item stats check" in m for m in caplog.messages)
    # an older reading never replaces a newer one; a newer one does
    import_export(repo, SV.replace("1795000000", "1794000000").replace("= 5,", "= 1,").encode())
    assert json.loads(repo.one("SELECT stats FROM item_link_stats WHERE item_string='4566::12919'")["stats"])["ITEM_MOD_STRENGTH_SHORT"] == 5
    import_export(repo, SV.replace("1795000000", "1796000000").replace("= 5,", "= 7,").encode())
    assert json.loads(repo.one("SELECT stats FROM item_link_stats WHERE item_string='4566::12919'")["stats"])["ITEM_MOD_STRENGTH_SHORT"] == 7


def _ig(repo, key, stats, **kw):
    e = {"t": (NOW - H) / 1000, "s": stats}
    e.update(kw)
    itemstats.import_saved(repo, {key: e}, ms=lambda s: int(float(s) * 1000))
    repo.commit()


def _world_with_game_stats(tmp_path):
    path, cid = _world(tmp_path)
    repo = SQLiteRepository(path)
    # the random-suffix belt the client files can't score: the game showed us this exact variant
    _ig(repo, f"{SUFFIX_BELT}::12718", {"ITEM_MOD_STRENGTH_SHORT": 9, "RESISTANCE0_NAME": 60})
    # New Sword: the game reports 6 str where the files say 5 -> the game's number wins
    _ig(repo, f"{NEW_SWORD}::", {"ITEM_MOD_STRENGTH_SHORT": 6, "ITEM_MOD_DAMAGE_PER_SECOND_SHORT": 12.5},
        d=[20, 30], sp=2.0, e="INVTYPE_WEAPON", c=2, sc=7)
    # an item missing from the client files entirely, listed on the AH
    _ig(repo, f"{WRIST_ONLY_IN_GAME}::", {"ITEM_MOD_STRENGTH_SHORT": 4, "RESISTANCE0_NAME": 40},
        e="INVTYPE_WRIST", c=4, sc=3, r=20, q=2)
    # stats check: Old Sword matches the files, the Buckler's armour doesn't
    _ig(repo, f"{OLD_SWORD}::", {"ITEM_MOD_STRENGTH_SHORT": 2})
    _ig(repo, f"{SHIELD}::", {"ITEM_MOD_STAMINA_SHORT": 3, "RESISTANCE0_NAME": 380})
    ing = IngestService(repo, clock=lambda: NOW)
    ing.import_bytes("addon", json.dumps({"observed_at": NOW - H // 2, "complete": True, "observations": [
        {"item_id": WRIST_ONLY_IN_GAME, "quantity": 1, "unit_buyout": 20_000, "auction_ref": "w1"},
        {"item_id": SUFFIX_BELT, "quantity": 1, "unit_buyout": 9_000, "auction_ref": "belt", "variant": "bz:12718;"},
        {"item_id": SUFFIX_BELT, "quantity": 1, "unit_buyout": 8_000, "auction_ref": "belt2", "variant": "bz:12719;"},
        {"item_id": NEW_SWORD, "quantity": 1, "unit_buyout": 50_000, "auction_ref": "s1"},
        {"item_id": RING_NEW, "quantity": 1, "unit_buyout": 30_000, "auction_ref": "r1"}]}).encode(),
        parser="json", market_id=MKT, scope="all")
    repo.commit()
    return path, cid


def test_upgrades_prefer_game_stats_score_suffixes_and_missing_items(tmp_path):
    path, cid = _world_with_game_stats(tmp_path)
    r = App(path, clock=lambda: NOW).dispatch("GET", "/api/upgrades", {"character_id": str(cid)}, b"")
    w = rules.DEFAULT_WEIGHTS["WARRIOR"]["Arms"]
    rows = {}
    for x in r["rows"]:
        rows.setdefault(x["item_id"], x)
    # the suffix variant the game showed us is scored, from the game's stats
    belt = rows[SUFFIX_BELT]
    assert belt["stats_source"] == "in game" and belt["item_key"] == f"{SUFFIX_BELT}|bz:12718;"
    assert abs(belt["gain"] - round(9 * w["str"] + 60 * w["armor"], 2)) < 0.01
    # the other suffix (12719) wasn't seen in game: listed, not scored
    vary = [v for v in r["vary"] if v["item_id"] == SUFFIX_BELT]
    assert [v["item_key"] for v in vary] == [f"{SUFFIX_BELT}|bz:12719;"]
    assert vary[0]["stats_source"] == "stats vary — not seen in game yet"
    # game stats beat the client files' for the same base item
    sw = next(x for x in r["rows"] if x["item_id"] == NEW_SWORD and x["slot"] == 16)
    assert sw["stats_source"] == "in game" and sw["diff"]["str"] == 4            # 6 vs the worn sword's 2
    # untouched items keep the client files' stats
    assert rows[RING_NEW]["stats_source"] == "game files"
    # an item the client files lack, scored from the game alone (class restriction can't be checked)
    wr = rows[WRIST_ONLY_IN_GAME]
    assert wr["stats_source"] == "in game" and wr["slot"] == 9 and wr["type"] == "Mail"
    assert any("class restriction" in f for f in wr["flags"])
    assert abs(wr["gain"] - round(4 * w["str"] + 40 * w["armor"], 2)) < 0.01
    # worn: the Buckler and Old Sword now come from the game too
    gear = {g["slot"]: g for g in r["gear"]}
    assert gear[17]["stats_source"] == "in game" and gear[17]["stats"]["armor"] == 380
    assert gear[11]["stats_source"] == "game files"
    # the check (base items in both): Old Sword matches; New Sword's strength and the Buckler's armour differ
    ck = r["stats_check"]
    assert (ck["compared"], ck["matching"], ck["mismatched"]) == (3, 1, 2) and ck["by_stat"] == {"armor": 1, "str": 1}
    bad = {m["item_id"]: m for m in ck["mismatches"]}
    assert bad[SHIELD]["differs"] == ["armor"] and bad[SHIELD]["game_files"]["armor"] == 400 and bad[SHIELD]["in_game"]["armor"] == 380
    assert bad[NEW_SWORD]["in_game"] == {"str": 6} and bad[NEW_SWORD]["game_files"] == {"str": 5}
    assert OLD_SWORD not in bad


def test_random_stats_item_plain_key_reading_is_not_trusted(tmp_path):
    path, cid = _world(tmp_path)
    repo = SQLiteRepository(path)
    # a reading for the belt's base (no suffix) must not score its suffix listings, nor a check row
    _ig(repo, f"{SUFFIX_BELT}::", {"ITEM_MOD_STRENGTH_SHORT": 50})
    r = App(path, clock=lambda: NOW).dispatch("GET", "/api/upgrades", {"character_id": str(cid)}, b"")
    assert SUFFIX_BELT not in {x["item_id"] for x in r["rows"]}
    assert r["excluded"].get("stats vary by suffix") == 1
    assert r["stats_check"]["compared"] == 0
