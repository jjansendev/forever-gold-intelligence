"""Upgrades for you: proficiency rules, slot comparisons, scoring, discount, gear/talent import and the
data repo's gear export. All ids, stats and prices are SYNTHETIC."""
import importlib.util
import json
from pathlib import Path

from goldintel.api.server import App
from goldintel.companion.importer import import_export, parse_item_link
from goldintel.db.repository import SQLiteRepository
from goldintel.gear import rules
from goldintel.gear.upgrades import family, profile, typical_price
from goldintel.ingest.service import IngestService
from goldintel.markets import canonical_market
from goldintel.services import Services
from goldintel.sources.hub import import_recipe_catalog

NOW = 1_795_000_000_000
H, DAY = 3_600_000, 86_400_000
MKT = "forever.us.pvp.horde"
NEU = "forever.us.pvp.neutral"
ROOT = Path(__file__).resolve().parents[2]


# ── rules ──────────────────────────────────────────────────────────────────────────────────────
def _armor(sub, inv=5, req=1, ac=None):
    return {"class_id": 4, "subclass_id": sub, "inv_type": inv, "req_level": req, "allow_class": ac}


def test_armor_proficiency_classic_rules():
    assert rules.usable("MAGE", 60, _armor(1))[0]
    assert not rules.usable("MAGE", 60, _armor(2))[0]                 # leather: not mage/priest/warlock
    assert rules.usable("ROGUE", 10, _armor(2))[0]
    assert not rules.usable("HUNTER", 39, _armor(3))[0]               # mail from 40
    assert rules.usable("HUNTER", 40, _armor(3))[0]
    ok, _, flags = rules.usable("SHAMAN", 38, _armor(3), level_ahead=3)
    assert ok and "mail from level 40" in flags
    assert rules.usable("WARRIOR", 10, _armor(3))[0]
    assert not rules.usable("PALADIN", 39, _armor(4))[0] and rules.usable("PALADIN", 40, _armor(4))[0]
    assert not rules.usable("HUNTER", 60, _armor(4))[0]               # plate: warrior/paladin only
    assert not rules.usable("ROGUE", 60, _armor(6, inv=14))[0] and rules.usable("SHAMAN", 20, _armor(6, inv=14))[0]
    assert not rules.usable("WARRIOR", 60, _armor(7, inv=28))[0] and rules.usable("PALADIN", 60, _armor(7, inv=28))[0]
    assert rules.usable("PRIEST", 60, _armor(0, inv=11))[0]           # rings: anyone


def test_weapon_class_and_level_rules():
    wand = {"class_id": 2, "subclass_id": 19, "inv_type": 26, "req_level": 20}
    assert rules.usable("MAGE", 20, wand)[0] and not rules.usable("WARRIOR", 60, wand)[0]
    assert not rules.usable("PRIEST", 60, {"class_id": 2, "subclass_id": 7, "inv_type": 13})[0]   # no swords
    assert rules.usable("DRUID", 60, {"class_id": 2, "subclass_id": 13, "inv_type": 13})[0]       # fist
    ok, why, _ = rules.usable("MAGE", 20, {**wand, "req_level": 25})
    assert not ok and why == "level too high"
    ok, _, flags = rules.usable("MAGE", 22, {**wand, "req_level": 25}, level_ahead=3)
    assert ok and flags == ["needs level 25"]
    # AllowableClass bit mask: mage = class 8 -> bit 128
    assert not rules.usable("ROGUE", 60, _armor(1, ac=128))[0] and rules.usable("MAGE", 60, _armor(1, ac=128))[0]
    assert rules.can_dual_wield("ROGUE", 5) and not rules.can_dual_wield("WARRIOR", 19) and not rules.can_dual_wield("SHAMAN", 60)


def test_spec_from_dominant_tree_and_leveling_default():
    t = [{"tab": 1, "points": 31}, {"tab": 2, "points": 20}, {"tab": 3, "points": 0}]
    s = rules.spec_of("WARRIOR", t)
    assert s["spec"] == "Arms" and "31/20/0" in s["basis"]
    assert rules.spec_of("MAGE", [{"tab": 3, "points": 5}])["spec"] == "Frost"
    s = rules.spec_of("ROGUE", [])
    assert s["spec"] == "Combat" and s["assumed"]
    assert rules.spec_of("PRIEST", [{"tab": 1, "points": 0}])["assumed"]
    tie = rules.spec_of("DRUID", [{"tab": 1, "points": 10}, {"tab": 3, "points": 10}])
    assert tie["spec"] == "Balance" and "tied" in tie["basis"]
    for cls, specs in rules.DEFAULT_WEIGHTS.items():
        assert set(specs) == set(rules.TREES[cls]), cls


def test_score_weights_and_weapon_dps():
    w = {"str": 1.0, "sta": 0.5, "dps": 6}
    s = rules.score({"str": 10, "sta": 4, "mod99": 3}, w, dps=20.0, slot_kind="melee")
    assert s["score"] == 10 + 2 + 120 and s["unscored"] == ["mod99"]
    assert rules.score({}, w, dps=20.0, slot_kind="off_hand")["score"] == 60          # off hand at half
    assert rules.score({}, {"rdps": 2}, dps=10.0, slot_kind="ranged")["score"] == 20
    assert rules.weapon_dps({"dmg_min": 20, "dmg_max": 40, "speed_ms": 2000}) == 15.0
    assert rules.weapon_dps({"dmg_max": 40}) is None


def test_profile_suffix_and_unknown():
    cat = {"stats": json.dumps({"base": {"str": 5}, "equip": {"ap": 10}}), "armor": 100}
    p = profile(cat)
    assert p["known"] and p["stats"] == {"str": 5, "ap": 10, "armor": 100}
    v = profile(cat, variant=True)
    assert not v["known"] and v["vary"] and v["basis"] == "stats vary by suffix"
    ig = profile(cat, variant=True, ingame={"ITEM_MOD_AGILITY_SHORT": 7, "RESISTANCE0_NAME": 90})
    assert ig["known"] and ig["stats"] == {"agi": 7, "armor": 90}
    assert not profile({"stats": None})["known"]
    assert family("6539") == ("6539", "6539|bz:;") and family("6539|bz:;28=5239")[0] == "6539"
    assert family("6539|bz:12718;28=5239") == ("6539|bz:12718;", "6539|bz:12718;")


def test_parse_item_link():
    p = parse_item_link("|cff1eff00|Hitem:15210:1897:0:0:0:0:1017:0:60:0:0:0:2:12718:42|h[Shortsword]|h|r")
    assert p == {"item_id": 15210, "enchant_id": 1897, "suffix_id": 1017, "bonus_ids": [12718, 42]}
    assert parse_item_link("item:3892::::::::40")["suffix_id"] is None
    assert parse_item_link("")["item_id"] is None


# ── end to end ─────────────────────────────────────────────────────────────────────────────────
OLD_SWORD, NEW_SWORD, BIG_AXE, SHIELD, RING_A, RING_B, RING_NEW, MAIL_CHEST, CLOTH_CHEST, SUFFIX_BELT, NO_STATS = range(9_800_001, 9_800_012)


def _gear_item(name, cls, sub, inv, stats, *, q=2, req=1, dmg=None, spd=None, armor=None, rnd=0, fx=None):
    e = {"name": name, "q": q, "ilvl": 40, "req": req, "cls": cls, "sub": sub, "inv": inv, "rnd": rnd}
    if stats is not None:
        e["st"] = stats
    if fx:
        e["fx"] = fx
    if dmg:
        e["dmg"], e["spd"] = dmg, spd
    if armor is not None:
        e["armor"] = armor
    return e


def _world(tmp_path, *, gear=True):
    path = str(tmp_path / "u.db")
    repo = SQLiteRepository(path)
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    repo.upsert_market(canonical_market("us", "pvp", "neutral"))
    import_recipe_catalog(repo, {"format": 1, "build": "test", "recipes": [], "items": {
        str(OLD_SWORD): _gear_item("Old Sword", 2, 7, 13, {"str": 2}, dmg=[10, 20], spd=2000),
        str(NEW_SWORD): _gear_item("New Sword", 2, 7, 13, {"str": 5}, dmg=[20, 30], spd=2000),
        str(BIG_AXE): _gear_item("Big Axe", 2, 1, 17, {"str": 10, "sta": 5}, dmg=[60, 80], spd=3500),
        str(SHIELD): _gear_item("Buckler", 4, 6, 14, {"sta": 3}, armor=400),
        str(RING_A): _gear_item("Ring A", 4, 0, 11, {"str": 8}),
        str(RING_B): _gear_item("Ring B", 4, 0, 11, {"str": 2}),
        str(RING_NEW): _gear_item("Ring New", 4, 0, 11, {"str": 5}, fx={"crit": 1}),
        str(MAIL_CHEST): _gear_item("Mail Vest", 4, 3, 5, {"str": 6}, armor=300, req=40),
        str(CLOTH_CHEST): _gear_item("Cloth Robe", 4, 1, 20, {"int": 9}, armor=50),
        str(SUFFIX_BELT): _gear_item("Willow Belt", 4, 2, 6, {}, rnd=1),
        str(NO_STATS): {"name": "Mystery Helm", "q": 2, "cls": 4, "sub": 2, "inv": 1},
    }, "gear_fields": {"stats": True}})
    cid = repo.upsert_character("Tank", "us", faction="horde", cls="WARRIOR", level=40, home_market_id=MKT)
    if gear:
        for slot, iid in ((16, OLD_SWORD), (17, SHIELD), (11, RING_A), (12, RING_B)):
            repo.conn.execute("INSERT INTO character_gear (character_id, slot, item_id, observed_at) VALUES (?,?,?,?)",
                              (cid, slot, iid, NOW - H))
        for tab, pts in ((1, 21), (2, 5), (3, 0)):
            repo.conn.execute("INSERT INTO character_talents VALUES (?,?,?,?,?,?)", (cid, tab, None, pts, "test", NOW - H))
    obs = [{"item_id": i, "quantity": 1, "unit_buyout": p, "auction_ref": f"a{i}{p}"} for i, p in (
        (NEW_SWORD, 50_000), (NEW_SWORD, 70_000), (BIG_AXE, 200_000), (RING_NEW, 30_000), (RING_B, 1_000),
        (MAIL_CHEST, 40_000), (CLOTH_CHEST, 10_000), (NO_STATS, 5_000))]
    obs.append({"item_id": SUFFIX_BELT, "quantity": 1, "unit_buyout": 9_000, "auction_ref": "belt", "variant": "bz:12718;"})
    ing = IngestService(repo, clock=lambda: NOW)
    ing.import_bytes("addon", json.dumps({"observed_at": NOW - H, "complete": True, "observations": obs}).encode(),
                     parser="json", market_id=MKT, scope="all")
    ing.import_bytes("addon", json.dumps({"observed_at": NOW - H, "complete": True, "observations": [
        {"item_id": NEW_SWORD, "quantity": 1, "unit_buyout": 40_000, "auction_ref": "n1"}]}).encode(),
        parser="json", market_id=NEU, scope="all")
    today = NOW // DAY
    for d in range(1, 11):                         # New Sword's typical price: 100g at the horde house
        repo.conn.execute("INSERT OR REPLACE INTO price_daily (market_id, item_key, day, market_value, units_listed, "
                          "listings, snapshots, outliers_removed, sources, confidence, computed_at) "
                          "VALUES (?,?,?,?,1,1,1,0,'addon',1,?)", (MKT, str(NEW_SWORD), today - d, 1_000_000, NOW))
    repo.commit()
    return path, cid


def test_upgrades_end_to_end(tmp_path):
    path, cid = _world(tmp_path)
    app = App(path, clock=lambda: NOW)
    r = app.dispatch("GET", "/api/upgrades", {"character_id": str(cid)}, b"")
    assert r["character"]["spec"] == "Arms" and r["weights_source"] == "default"
    w = rules.DEFAULT_WEIGHTS["WARRIOR"]["Arms"]
    rows = {(x["item_id"], x["slot"]): x for x in r["rows"]}
    # main hand: New Sword vs Old Sword: 3 str + dps (25/2 - 15/2 = 5) * dps weight
    sw = rows[(NEW_SWORD, 16)]
    assert abs(sw["gain"] - round(3 * w["str"] + 5 * w["dps"], 2)) < 0.01
    assert sw["price"] == 50_000 and sw["typical"] == 1_000_000 and sw["discount"] == 0.95
    assert sw["per_gold"] == round(sw["gain"] / 5, 3)
    assert sw["diff"]["str"] == 3 and sw["diff"]["weapon_dps"] == 5
    # rings: compared with the weaker one (Ring B, 2 str)
    rn = rows[(RING_NEW, 12)]
    assert abs(rn["gain"] - round(3 * w["str"] + 1 * w["crit"], 2)) < 0.01 and "weaker" in rn["note"]
    # two-hander vs sword + shield together
    ax = rows.get((BIG_AXE, 16))
    base = 2 * w["str"] + 7.5 * w["dps"] + 3 * w["sta"] + 400 * w["armor"]
    cand = 10 * w["str"] + 5 * w["sta"] + 20 * w["dps"]
    assert ax and abs(ax["gain"] - round(cand - base, 2)) < 0.01 and ax["replaces_also"]["item_id"] == SHIELD
    # warriors wear mail at 40; the cloth robe has nothing a warrior weighs except armour
    assert (MAIL_CHEST, 5) in rows
    ex = r["excluded"]
    assert ex.get("stats vary by suffix") == 1 and r["vary"][0]["item_id"] == SUFFIX_BELT
    assert ex.get("no stats in your item database") == 1
    assert ex.get("the item you already wear", 0) + ex.get("not an upgrade", 0) >= 1      # Ring B itself
    # neutral as an option: the same sword there too
    r2 = app.dispatch("GET", "/api/upgrades", {"character_id": str(cid), "neutral": "1"}, b"")
    houses = {x["house"] for x in r2["rows"] if x["item_id"] == NEW_SWORD}
    assert houses == {"horde", "neutral"}
    neu = next(x for x in r2["rows"] if x["item_id"] == NEW_SWORD and x["house"] == "neutral")
    assert neu["typical"] is None and neu["discount"] is None          # no history there: no discount claimed
    # filters
    r3 = app.dispatch("GET", "/api/upgrades", {"character_id": str(cid), "slot": "finger"}, b"")
    assert {x["slot"] for x in r3["rows"]} <= {11, 12} and r3["rows"]
    r4 = app.dispatch("GET", "/api/upgrades", {"character_id": str(cid), "max_price": "45000"}, b"")
    assert all(x["price"] <= 45_000 for x in r4["rows"])
    r5 = app.dispatch("GET", "/api/upgrades", {"character_id": str(cid), "discount_only": "1"}, b"")
    assert {x["item_id"] for x in r5["rows"]} == {NEW_SWORD}


def test_upgrades_weights_are_editable(tmp_path):
    path, cid = _world(tmp_path)
    app = App(path, clock=lambda: NOW)
    app.dispatch("POST", "/api/upgrades/weights", {}, json.dumps(
        {"class": "WARRIOR", "spec": "Arms", "weights": {"int": 1.0}}).encode())
    r = app.dispatch("GET", "/api/upgrades", {"character_id": str(cid)}, b"")
    assert r["weights_source"] == "yours" and r["weights"] == {"int": 1.0}
    assert {x["item_id"] for x in r["rows"]} == {CLOTH_CHEST}
    app.dispatch("POST", "/api/upgrades/weights", {}, json.dumps({"class": "WARRIOR", "spec": "Arms", "weights": None}).encode())
    assert app.dispatch("GET", "/api/upgrades", {"character_id": str(cid)}, b"")["weights_source"] == "default"


def test_off_hands_skipped_with_a_two_hander_and_empty_slots(tmp_path):
    path, cid = _world(tmp_path, gear=False)
    repo = SQLiteRepository(path)
    repo.conn.execute("INSERT INTO character_gear (character_id, slot, item_id, observed_at) VALUES (?,?,?,?)",
                      (cid, 16, BIG_AXE, NOW - H))
    repo.commit()
    r = App(path, clock=lambda: NOW).dispatch("GET", "/api/upgrades", {"character_id": str(cid)}, b"")
    assert r["character"]["spec"] == "Arms" and "leveling" in r["character"]["spec_basis"]
    rows = {(x["item_id"], x["slot"]) for x in r["rows"]}
    assert (NEW_SWORD, 17) not in rows                         # no off hand while wielding a two-hander
    assert (RING_NEW, 11) in rows or (RING_NEW, 12) in rows    # empty ring slot: anything with stats beats it


def test_typical_price_family_takes_modifier_only_keys(tmp_path):
    path, _ = _world(tmp_path)
    svc = Services(SQLiteRepository(path), clock=lambda: NOW)
    svc.repo.conn.execute("INSERT INTO price_daily (market_id, item_key, day, market_value, units_listed, listings, "
                          "snapshots, outliers_removed, sources, confidence, computed_at) VALUES (?,?,?,?,1,1,1,0,'x',1,?)",
                          (MKT, f"{RING_NEW}|bz:;28=5239", NOW // DAY - 1, 80_000, NOW))
    t = typical_price(svc, MKT, str(RING_NEW), NOW // DAY)
    assert t["value"] == 80_000 and t["days"] == 1
    assert typical_price(svc, MKT, f"{RING_NEW}|bz:12718;", NOW // DAY)["value"] is None


# ── importer: gear and talents from the addon's saved data ────────────────────────────────────────
SV = """GoldIntelDB = {
 ["schema"] = 1,
 ["characters"] = {
  ["Player-1-0001"] = {
   ["info"] = { ["name"] = "Gearhead", ["class"] = "HUNTER", ["race"] = "Orc", ["level"] = 39, ["faction"] = "horde", ["region"] = "us" },
   ["gear"] = { ["t"] = 1795000000, ["level"] = 40, ["items"] = {
     { ["s"] = 18, ["id"] = 2825, ["link"] = "|cff0070dd|Hitem:2825::::::-19:0:40|h[Bow of Searing Arrows]|h|r",
       ["stats"] = { ["ITEM_MOD_AGILITY_SHORT"] = 5, ["ITEM_MOD_DAMAGE_PER_SECOND_SHORT"] = 21.5 } },
     { ["s"] = 1, ["id"] = 3892, ["link"] = "|cffffffff|Hitem:3892::::::::40|h[Hat]|h|r" },
     { ["s"] = 99, ["id"] = 1 },
   } },
   ["talents"] = { ["t"] = 1795000000, ["via"] = "GetTalentInfo", ["tabs"] = {
     { ["i"] = 1, ["name"] = "Beast Mastery", ["points"] = 21 }, { ["i"] = 2, ["name"] = "Marksmanship", ["points"] = 10 },
     { ["i"] = 3, ["name"] = "Survival" } } },
  },
 },
}
"""


def test_importer_stores_gear_and_talents(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "i.db"))
    import_export(repo, SV.encode())
    cid = repo.one("SELECT character_id, level FROM character")
    assert cid["level"] == 40                               # gear snapshot is newer than the login info
    g = {r["slot"]: dict(r) for r in repo.query("SELECT * FROM character_gear")}
    assert set(g) == {1, 18}                                # slot 99 dropped
    assert g[18]["suffix_id"] == -19 and json.loads(g[18]["stats"])["ITEM_MOD_AGILITY_SHORT"] == 5
    assert g[18]["link"].startswith("|cff0070dd|Hitem:2825") and g[1]["suffix_id"] is None and g[1]["stats"] is None
    t = {r["tab"]: dict(r) for r in repo.query("SELECT * FROM character_talents")}
    assert t[1]["points"] == 21 and t[3]["points"] is None and t[1]["via"] == "GetTalentInfo"
    # an older snapshot never replaces a newer one
    import_export(repo, SV.replace("1795000000", "1794000000").replace("21.5", "1").encode())
    assert json.loads(repo.one("SELECT stats FROM character_gear WHERE slot=18")["stats"])["ITEM_MOD_DAMAGE_PER_SECOND_SHORT"] == 21.5


# ── data repo: gear fields from the client tables ─────────────────────────────────────────────────
def _recipes_mod():
    spec = importlib.util.spec_from_file_location("datarepo_recipes", ROOT / "data-repo" / "recipes.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_data_repo_build_gear_from_client_columns():
    m = _recipes_mod()

    def sparse(**kw):
        base = {"ID": "0", "Display_lang": "x", "OverallQualityID": "2", "ItemLevel": "30", "RequiredLevel": "25",
                "InventoryType": "0", "AllowableClass": "-1", "ItemDelay": "0", "Resistances_0": "0",
                "MinDamage_0": "0", "MaxDamage_0": "0", "RandomSelect": "0", "ItemRandomSuffixGroupID": "0",
                "DmgVariance": "0.4", "Flags_1": "0"}
        for k in range(10):
            base[f"StatModifier_bonusStat_{k}"], base[f"StatModifier_bonusAmount_{k}"] = "-1", "0"
        base.update({k: str(v) for k, v in kw.items()})
        return base
    rows = [sparse(ID=1, InventoryType=5, Resistances_0=120, StatModifier_bonusStat_0=4, StatModifier_bonusAmount_0=7,
                   StatModifier_bonusStat_1=7, StatModifier_bonusAmount_1=3, StatModifier_bonusStat_2=77,
                   StatModifier_bonusAmount_2=2, AllowableClass=128),
            sparse(ID=2, InventoryType=13, ItemDelay=2000, MinDamage_0=20, MaxDamage_0=30),
            sparse(ID=3, InventoryType=6, RandomSelect=55),
            sparse(ID=4, InventoryType=0)]
    t = {"ItemSparse": rows,
         "ItemEffect": [{"ID": "10", "SpellID": "500", "TriggerType": "1"}, {"ID": "11", "SpellID": "501", "TriggerType": "0"}],
         "ItemXItemEffect": [{"ItemID": "1", "ItemEffectID": "10"}, {"ItemID": "1", "ItemEffectID": "11"}],
         "SpellEffect": [{"SpellID": "500", "DifficultyID": "0", "Effect": "6", "EffectAura": "99", "EffectBasePoints": "20",
                          "EffectDieSides": "0", "EffectMiscValue_0": "0"},
                         {"SpellID": "501", "DifficultyID": "0", "Effect": "6", "EffectAura": "99", "EffectBasePoints": "50",
                          "EffectDieSides": "0", "EffectMiscValue_0": "0"}]}
    cls = {1: (4, 3), 2: (2, 7), 3: (4, 2), 4: (15, 0)}
    g, has = m.build_gear(t, {int(r["ID"]): r for r in rows}, cls)
    assert has["stats"] and has["armor"] and has["damage_columns"] and has["random"]
    assert g[1] == {"inv": 5, "acls": 128, "st": {"str": 7, "sta": 3, "mod77": 2}, "fx": {"ap": 20}, "armor": 120, "rnd": 0}
    assert g[2]["dmg"] == [20, 30] and g[2]["spd"] == 2000 and "acls" not in g[2]
    assert g[3]["rnd"] == 1 and 4 not in g
    # a client without those columns: fields left out (unknown), damage from the item-level table
    bare = [{k: v for k, v in r.items() if not k.startswith(("Resistances", "MinDamage", "MaxDamage", "StatModifier"))} for r in rows]
    t2 = {"ItemSparse": bare, "ItemDamageOneHand": [{"ItemLevel": "30", "Quality_2": "10.0"}]}
    g2, has2 = m.build_gear(t2, {int(r["ID"]): r for r in bare}, cls)
    assert not has2["stats"] and "st" not in g2[1] and "armor" not in g2[1]
    assert g2[2]["dmg"] == [16.0, 24.0] and g2[2]["dmg_src"] == "table"     # 10 dps * 2 s = 20 avg, +-20%


def test_import_recipe_catalog_gear_columns(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "c.db"))
    import_recipe_catalog(repo, {"format": 1, "build": "t", "recipes": [], "gear_fields": {"stats": True}, "items": {
        "5": {"name": "Sword", "cls": 2, "sub": 7, "inv": 13, "req": 20, "st": {"str": 3}, "fx": {"ap": 10},
              "dmg": [5, 9], "spd": 1800, "rnd": 0, "acls": 1},
        "6": {"name": "Linen", "cls": 7, "sub": 5}}})
    r = dict(repo.one("SELECT * FROM catalog_item WHERE item_id=5"))
    assert r["inv_type"] == 13 and r["req_level"] == 20 and r["dmg_max"] == 9 and r["speed_ms"] == 1800
    assert json.loads(r["stats"]) == {"base": {"str": 3}, "equip": {"ap": 10}} and r["allow_class"] == 1
    assert repo.one("SELECT inv_type, stats FROM catalog_item WHERE item_id=6")["stats"] is None
    assert repo.get_setting("catalog.gear_fields") == {"stats": True}


def test_addon_export_round_trip_gear(tmp_path):
    """The addon's Gear.lua data, written like WoW writes SavedVariables, imports into the new tables."""
    import sys
    import pytest
    sys.path.insert(0, str(ROOT / "tools"))
    import luarun
    if luarun.find_lib() is None:
        pytest.skip("liblua 5.4 not installed")
    sv = tmp_path / "GoldIntel.lua"
    assert luarun.run_addon_tests(str(sv)) is None
    repo = SQLiteRepository(str(tmp_path / "rt.db"))
    import_export(repo, sv.read_bytes())
    g = repo.one("SELECT * FROM character_gear WHERE slot=16")
    assert g["item_id"] == 15210 and g["suffix_id"] == 1017 and json.loads(g["stats"]) == {"ITEM_MOD_STRENGTH_SHORT": 4.0}
    pts = {r["tab"]: r["points"] for r in repo.query("SELECT tab, points FROM character_talents")}
    assert pts == {1: 2, 2: 10, 3: 0}
    svc = Services(repo, clock=lambda: NOW)
    from goldintel.gear.upgrades import upgrades
    cid = repo.one("SELECT character_id FROM character")["character_id"]
    assert upgrades(svc, cid, None)["character"]["spec"] == "Fire"


def test_discount_filter_runs_before_the_per_slot_quota(tmp_path, monkeypatch):
    """GB-181 / GAP-006: rows the 'below typical price' filter removes used up the slot's MAX_PER_SLOT
    places, so a slot whose best rows aren't discounted showed nothing though a discounted upgrade existed."""
    from goldintel.gear import upgrades as up
    path, cid = _world(tmp_path)
    app = App(path, clock=lambda: NOW)
    rows = app.dispatch("GET", "/api/upgrades", {"character_id": str(cid)}, b"")["rows"]
    slot16 = [x for x in rows if x["slot"] == 16]
    assert len(slot16) >= 2
    last = slot16[-1]["item_key"]                                     # ranked last in the slot: the only discounted one
    monkeypatch.setattr(up, "typical_price", lambda svc, m, key, today: {
        "value": 10 ** 9 if key == last else 1, "basis": "test", "days": 10})
    monkeypatch.setattr(up, "MAX_PER_SLOT", 1)
    r = app.dispatch("GET", "/api/upgrades", {"character_id": str(cid), "discount_only": "1"}, b"")
    assert [x["item_key"] for x in r["rows"] if x["slot"] == 16] == [last]
    assert r["excluded"]["not below its typical price"] >= len(slot16) - 1


def test_upgrade_listing_age_is_the_oldest_listing_of_a_price_tie(tmp_path):
    """New Sword's cheapest price (50,000) is also asked by an older listing first seen 10 h before the latest scan
    (inserted after the fresh one, so a higher obs_id): the oldest listing wins the tie (owner decision 2026-12-17)."""
    path, cid = _world(tmp_path)
    repo = SQLiteRepository(path)
    old = repo.conn.execute("INSERT INTO ingest_batch (source, content_sha256, market_id, observed_at, ingested_at, complete, "
                            "scope, status, note) VALUES ('addon', 'tie-old', ?, ?, ?, 1, 'all', 'ok', 'tie')",
                            (MKT, NOW - 11 * H, NOW - 11 * H)).lastrowid
    new = repo.one("SELECT batch_id FROM auction_observation WHERE market_id=? AND observed_at=? LIMIT 1", (MKT, NOW - H))["batch_id"]
    for batch, at in ((old, NOW - 11 * H), (new, NOW - H)):
        repo.conn.execute("INSERT INTO auction_observation (batch_id, source, market_id, item_key, item_id, auction_ref, "
                          "quantity, unit_buyout, listing_count, observed_at, confidence) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                          (batch, "addon", MKT, str(NEW_SWORD), NEW_SWORD, "tie-listing", 1, 50_000, 1, at, 0.9))
    repo.commit()
    repo.close()
    r = App(path, clock=lambda: NOW).dispatch("GET", "/api/upgrades", {"character_id": str(cid)}, b"")
    sw = next(x for x in r["rows"] if x["item_id"] == NEW_SWORD and x["slot"] == 16)
    assert sw["price"] == 50_000 and sw["listing_age_h"] == 10.0
